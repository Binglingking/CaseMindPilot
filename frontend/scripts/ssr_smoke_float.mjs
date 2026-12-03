// SSR 冒烟（bug单#22 验收）：缩略徽标/画中画两态组件在真实与边界任务形态下可渲染。
// 用 esbuild 打包成 CJS 临时文件后由 node 执行 renderToString。
import { execSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';

const entry = `
import { createElement } from 'react';
import { renderToString } from 'react-dom/server';
import CompactTaskBadge, { aggregateTasks } from './src/components/CompactTaskBadge.jsx';
import FloatTaskList from './src/components/FloatContent.jsx';

const cases = [
  ['running-batch', [{ id: '1', kind: 'batch', label: '批量生成 · 测试用例', status: 'running', total: 5, done: 2, failed: 0, current: '登录模块', question: '针对登录模块生成' }]],
  ['running-single', [{ id: '2', kind: 'req_analysis', label: '需求分析', status: 'running', progress: 45, question: '分析需求' }]],
  ['done+failed', [
    { id: '3', kind: 'xmind', label: '生成 XMind', status: 'done' },
    { id: '4', kind: 'batch', label: '批量生成 · 测试用例', status: 'failed', total: 3, done: 1, failed: 2 },
  ]],
  ['interrupted', [{ id: '5', kind: 'batch', label: '批量生成', status: 'interrupted' }]],
  ['done-all', [{ id: '6', kind: 'qa', label: '问答', status: 'done' }]],
  ['partial', [{ id: '7', kind: 'batch', label: '批量', status: 'partial', total: 4, done: 3, failed: 1 }]],
  ['empty', []],
  ['weird-fields', [{ id: '8', label: null, kind: 'unknown_kind', status: 'running', total: null, done: null, failed: null, progress: null, question: 123 }]],
];

let fail = 0;
for (const [name, tasks] of cases) {
  try {
    const agg = aggregateTasks(tasks, null);
    if (agg.status) {
      // 应用内 64px / 画中画缩略窗 48px 两种尺寸都过一遍
      for (const size of [64, 48]) {
        const html = renderToString(CompactTaskBadge({ tasks, size, onExpand: () => {}, onClose: () => {} }));
        if (!html || html.length < 10) throw new Error('empty html for size ' + size);
      }
    }
    console.log('OK  badge', name, '->', agg.status, agg.pct + '%');
  } catch (e) { fail++; console.log('FAIL badge', name, e.message); }
}

// tracker（五阶段/记忆构建）聚合
try {
  const agg = aggregateTasks([], { running: true, pct: 62, label: '五阶段分析' });
  if (agg.status !== 'running' || agg.pct !== 62) throw new Error('tracker agg wrong: ' + JSON.stringify(agg));
  renderToString(CompactTaskBadge({ tasks: [], tracker: { running: true, pct: 62, label: '五阶段分析' }, size: 48 }));
  console.log('OK  tracker-only running');
} catch (e) { fail++; console.log('FAIL tracker', e.message); }

// 空任务渲染为 null
try {
  const html = renderToString(CompactTaskBadge({ tasks: [] }));
  if (html !== '') throw new Error('expected empty, got ' + html);
  console.log('OK  empty -> null');
} catch (e) { fail++; console.log('FAIL empty', e.message); }

// 画中画完整列表（SSR 下 useTaskFeed 轮询不执行，仅验证渲染路径）
// 注意：必须经 createElement 进入 React 渲染器，直接函数调用会让 hooks 失去 dispatcher
try {
  const html = renderToString(createElement(FloatTaskList));
  if (!html || !html.includes('任务浮窗')) throw new Error('missing list header');
  if (!html.includes('清理历史')) throw new Error('missing clear-history button');
  console.log('OK  FloatTaskList');
} catch (e) { fail++; console.log('FAIL FloatTaskList', e.message); }

console.log(fail === 0 ? 'SSR SMOKE PASS' : 'SSR SMOKE FAIL');
process.exit(fail === 0 ? 0 : 1);
`;
writeFileSync('frontend/.ssr-smoke-float.jsx', entry);
execSync('npx esbuild frontend/.ssr-smoke-float.jsx --bundle --platform=node --outfile=frontend/.ssr-smoke-float.cjs --jsx=automatic --loader:.js=jsx --external:react --external:react-dom --external:react/jsx-runtime', { stdio: 'inherit', cwd: 'D:/CaseMindPilot' });
execSync('node frontend/.ssr-smoke-float.cjs', { stdio: 'inherit', cwd: 'D:/CaseMindPilot' });
