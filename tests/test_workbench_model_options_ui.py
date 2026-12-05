"""Client round-trip checks complement the connected-browser acceptance."""
from pathlib import Path
from subprocess import run as run_command


def test_current_condition_editor_round_trips_alternatives_and_explicit_unrestricted_values():
    script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const source = readFileSync('middle_platform/web/workbench/app.js', 'utf8');
const definition = name => source.match(new RegExp(`function ${name}\\([^]*?\\n}\\n`))[0];
const formConditions = new Function(`${definition('formConditions')}; return formConditions;`)();
const alternatives = {model_options: [{brand: '苹果', model: '15 Pro'}, {brand: '苹果', model: '16 Pro'}],
  options: {capacity: ['128G', '256G'], color: ['黑色', '蓝色']}, original: true, battery_min: 85,
  warranty_days_min: 30, location: '深圳', purchase_channel: '国行', excluded: ['扩容'], unrestricted: ['condition']};
assert.deepEqual(formConditions({brand: '', model: '', model_options: '苹果 | 15 Pro\n苹果 | 16 Pro',
  capacity: '128G / 256G', color: '黑色 / 蓝色', condition: '不限', original: 'true', battery_min: '85',
  battery_max: '', warranty_days_min: '30', location: '深圳', purchase_channel: '国行', excluded: '扩容'}, alternatives), alternatives);
const scalar = formConditions({brand: '苹果', model: '15 Pro', model_options: '', capacity: '256G', color: '黑色',
  condition: '', original: '', battery_min: '', battery_max: '', warranty_days_min: '', location: '',
  purchase_channel: '', excluded: ''}, alternatives);
assert.deepEqual(scalar, {brand: '苹果', model: '15 Pro', capacity: '256G', color: '黑色'});
assert.deepEqual(formConditions({capacity: '不限'}, {capacity: '128G', options: {color: ['黑色', '蓝色']}}),
  {options: {color: ['黑色', '蓝色']}, unrestricted: ['capacity']});
assert.throws(() => formConditions({brand: '苹果', model: '15 Pro', model_options: '苹果 | 15 Pro\n苹果 | 16 Pro'}), /机型/);
assert.throws(() => formConditions({model_options: '苹果 | 15 Pro'}), /机型/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_split_and_merge_preserve_complete_input_drafts_when_version_conflict_refreshes():
    script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const source = readFileSync('middle_platform/web/workbench/app.js', 'utf8');
const definition = name => source.match(new RegExp(`(?:async )?function ${name}\\([^]*?\\n}\\n`))[0];
const original = {id: 'demand-1', _version: 2, filters: {model: 'iPhone 14'}, quantity: 5};
const state = {demands: [{id: 'demand-2', _version: 3, filters: {model: 'iPhone 14'}, quantity: 3}]};
const entered = {brand: '', model: '', model_options: '苹果 | iPhone 14\n苹果 | iPhone 15 Pro',
  capacity: '128G / 256G', color: '不限', original: 'true', battery_min: '88', quantity: '4',
  reason: '按两条原文核对的草稿', quantity_confirmed: 'on', demand_ids: 'demand-2'};
const ui = {};
let modal;
let retry;
let payload;
const api = async (url, options) => {
  if (!options) return {...original, _version: 5, filters: {model: 'iPhone 16'}, quantity: 6};
  payload = options.body;
  throw {status: 409, message: 'version changed'};
};
class Inputs {
  constructor(form) {this.values = form;}
  [Symbol.iterator]() {return Object.entries(this.values)[Symbol.iterator]();}
  getAll(key) {return [this.values[key]].filter(Boolean);}
}
const load = new Function('ui', 'state', 'FormData', 'api', 'openModal', 'conflict', 'refresh',
  'detailUrl', 'escape', 'closeModal', 'toast', 'showMatter',
  `${definition('formConditions')}; ${definition('submitOperation')}; return submitOperation;`);
const submitOperation = load(ui, state, Inputs, api, value => {modal = value;},
  (error, callback) => {retry = callback;}, async () => {}, (...values) => values.join('/'),
  value => value, () => {}, () => {}, async () => {});
ui.operation = {type: 'merge', id: original.id, subject: original, version: original._version};
await submitOperation(entered);
await modal.onSubmit();
await retry();
assert.equal(ui.operation.version, 5);
assert.deepEqual(ui.operation.draft, entered);
assert.equal(payload.quantity, 4);
const splitDraft = {reason: '保留完整拆分草稿', part0_model: 'iPhone 14', part0_quantity: '2',
  part0_color: '黑色', part1_model: 'iPhone 15 Pro', part1_quantity: '3', part1_color: '不限'};
ui.operation = {type: 'split', id: original.id, subject: original, version: original._version};
await submitOperation(splitDraft);
await modal.onSubmit();
await retry();
assert.deepEqual(ui.operation.draft, splitDraft);
assert.equal(payload.parts[1].filters.unrestricted[0], 'color');
const renderSource = definition('renderOperation');
assert.match(renderSource, /operation\.draft/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
