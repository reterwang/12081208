export function environmentFor(state = {}, session = {}) {
  const mode = session?.mode || state?.connection?.mode || state?.mode || '';
  const connected = mode === 'connected';
  const synthetic = mode === 'simulation' || state?.synthetic === true;
  const simulationAllowed = mode === 'simulation' || connected && state?.synthetic === true;
  const known = typeof state?.synthetic === 'boolean';
  return {
    connected,
    synthetic,
    simulationAllowed,
    title: connected ? known ? synthetic ? '已连接测试中台' : '已连接中台' : '中台连接模式' : mode === 'simulation' ? '本地模拟环境' : '环境待核实',
    chip: connected ? synthetic ? '中台测试环境' : '中台连接' : mode === 'simulation' ? '模拟环境' : '环境待核实',
    description: connected ? known ? synthetic ? '共享中台测试数据 · 送达按回执核实' : '按原中台权限与当前账本核验' : '登录后读取上游连接与运行状态' : mode === 'simulation' ? '演示数据 · 未连接真实微信' : '等待服务返回运行模式',
    runLabel: connected ? '当前中台运行' : mode === 'simulation' ? '本次演练' : '当前运行',
  };
}
