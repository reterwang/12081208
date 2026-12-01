"""Deterministic checks for the sandbox's passive quiet-window observation."""
import pytest

from middle_platform.config import Settings
from middle_platform.sandbox_runtime import SandboxRuntime
from middle_platform.store import TradeConflict


class ManualClock:
    def __init__(self, value=100):
        self.value = value
        self.anchor = {"frozen": False}

    def __call__(self):
        return self.value


class PassiveTimer:
    def __init__(self, delay, callback):
        self.delay, self.callback = delay, callback
        self.daemon, self.started = False, False

    def start(self):
        self.started = True


@pytest.fixture
def probe_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr("middle_platform.sandbox_runtime.threading.Timer", PassiveTimer)
    model_gateway = "https://model.example.invalid/v1"
    settings = Settings(scope="e2e-probe", data_dir=str(tmp_path), sandbox_enabled=True,
                        model_url=model_gateway, sandbox_model_allowed_url=model_gateway)
    runtime = SandboxRuntime(settings)
    clock = ManualClock()
    runtime.active["clock"] = clock
    runtime.active["service"].store.clock = clock
    runtime.store.put("batch", "probe-batch", {"type": "wechat.message", "state": "waiting", "quiet_at": 130})
    return runtime, clock


def test_probe_records_actual_observation_without_business_or_model_changes(probe_runtime):
    runtime, clock = probe_runtime
    previous = runtime.store.get("batch", "probe-batch")
    result = runtime.quiet_probe("probe-batch")
    timer = next(iter(runtime.quiet_probes.values()))
    assert timer.started and timer.daemon and timer.delay == pytest.approx(29.9)
    clock.value = 129.9
    timer.callback()
    observation = runtime.evidence.rows(runtime.run_id)[-1]
    assert observation["kind"] == "quiet_probe" and observation["probe_id"] == result["probe_id"]
    assert observation["business_time"] == 129.9 and observation["state"] == "waiting"
    assert not observation["recognition_present"] and observation["model_requests"] == 0
    assert runtime.store.get("batch", "probe-batch") == previous
    assert runtime.evidence.count() == 0


def test_delayed_probe_records_late_time_without_fabricating_a_boundary_pass(probe_runtime):
    runtime, clock = probe_runtime
    runtime.quiet_probe("probe-batch")
    clock.value = 130.2
    next(iter(runtime.quiet_probes.values())).callback()
    observation = runtime.evidence.rows(runtime.run_id)[-1]
    assert observation["business_time"] > observation["quiet_at"]


def test_probe_keeps_captured_run_scope_after_reset(probe_runtime):
    runtime, clock = probe_runtime
    previous_run, previous_scope = runtime.run_id, runtime.store.scope
    runtime.quiet_probe("probe-batch")
    timer = next(iter(runtime.quiet_probes.values()))
    runtime.reset("probe-next", {})
    clock.value = 129.9
    timer.callback()
    old_observation = runtime.evidence.rows(previous_run)[-1]
    assert old_observation["kind"] == "quiet_probe" and old_observation["scope"] == previous_scope
    assert all(row["kind"] != "quiet_probe" for row in runtime.evidence.rows(runtime.run_id))


def test_probe_rejects_duplicate_frozen_late_or_missing_batch(probe_runtime):
    runtime, clock = probe_runtime
    clock.anchor["frozen"] = True
    with pytest.raises(TradeConflict):
        runtime.quiet_probe("probe-batch")
    clock.anchor["frozen"] = False
    clock.value = 130
    with pytest.raises(TradeConflict):
        runtime.quiet_probe("probe-batch")
    clock.value = 100
    with pytest.raises(TradeConflict):
        runtime.quiet_probe("missing")
    runtime.quiet_probe("probe-batch")
    with pytest.raises(TradeConflict):
        runtime.quiet_probe("probe-batch")
