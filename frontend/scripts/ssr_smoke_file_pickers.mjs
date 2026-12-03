// SSR 冒烟（bug单#30）：文件引用下拉组件在各模式组数/候选/选中/busy 形态下可渲染。
// 用 esbuild 打包成 CJS 临时文件后由 node 执行 renderToString。
import { execSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';

const entry = `
import { createElement } from 'react';
import { renderToString } from 'react-dom/server';
import FilePickers from './src/components/FilePickers.jsx';

const GROUPS_3 = [
  { key: 'docs', label: '需求文档', icon: 'description', color: 'var(--c-info)' },
  { key: 'xmind', label: 'Xmind', icon: 'account_tree', color: 'var(--c-warn)' },
  { key: 'cases', label: '测试用例', icon: 'fact_check', color: 'var(--c-primary)' },
];
const SOURCES = {
  docs: [{ key: 'doc:/p/a.md', label: '需求说明书.md', mention: { type: 'doc', path: '/p/a.md', name: '需求说明书.md' } }],
  xmind: [{ key: 'ox:x.md', label: 'x.md', mention: { type: 'output', kind: 'xmind', filename: 'x.md' } }],
  cases: [{ key: 'lc:1', label: '登录用例.json', mention: { type: 'legacy_case', file_id: '1', name: '登录用例.json' } }],
};
const PICKED = { docs: [{ type: 'doc', path: '/p/a.md', name: '需求说明书.md' }], xmind: [], cases: [] };

function must(cond, msg) { if (!cond) throw new Error(msg); }

let fail = 0;
function run(name, fn) {
  try { fn(); console.log('OK ', name); }
  catch (e) { fail++; console.log('FAIL', name, e.message); }
}

// 三组（case_review/testcase）：组按钮 + 行尾提示
run('three-groups', () => {
  const html = renderToString(createElement(FilePickers, {
    groups: GROUPS_3, sources: {}, picks: {}, busy: false,
    openKey: null, onOpenChange: () => {}, onToggle: () => {}, onClearGroup: () => {},
    hint: '三类可任意组合',
  }));
  must(html.includes('需求文档') && html.includes('Xmind') && html.includes('测试用例'), 'missing group labels');
  must(html.includes('三类可任意组合'), 'missing hint');
  must(!html.includes('暂无可选文件'), 'panel should be closed');
});

// 单组（req_analysis 仅需求文档）
run('single-group', () => {
  const html = renderToString(createElement(FilePickers, {
    groups: [GROUPS_3[0]], sources: {}, picks: {}, busy: false,
    openKey: null, onOpenChange: () => {}, onToggle: () => {}, onClearGroup: () => {},
    hint: '可选：勾选文件作为参考资料注入',
  }));
  must(html.includes('需求文档'), 'missing docs label');
  must(!html.includes('Xmind') && !html.includes('测试用例'), 'unexpected groups');
  must(html.includes('可选：勾选文件作为参考资料注入'), 'missing hint');
});

// 面板展开：候选渲染 + 选中角标 + 清空按钮 + 勾选态
run('open-panel-selected', () => {
  const html = renderToString(createElement(FilePickers, {
    groups: GROUPS_3, sources: SOURCES, picks: PICKED, busy: false,
    openKey: 'docs', onOpenChange: () => {}, onToggle: () => {}, onClearGroup: () => {},
    hint: null,
  }));
  must(html.includes('需求说明书.md'), 'missing candidate label');
  must(html.includes('(1)'), 'missing pick count badge');
  must(html.includes('清空该组选择'), 'missing clear button');
  must(html.includes('checked=""'), 'missing checked state');
  must(!html.includes('暂无可选文件'), 'empty hint in non-empty panel');
});

// 展开空组：暂无可选文件
run('open-panel-empty', () => {
  const html = renderToString(createElement(FilePickers, {
    groups: GROUPS_3, sources: {}, picks: {}, busy: false,
    openKey: 'cases', onOpenChange: () => {}, onToggle: () => {}, onClearGroup: () => {},
    hint: null,
  }));
  must(html.includes('暂无可选文件'), 'missing empty hint');
});

// busy：按钮禁用
run('busy-disabled', () => {
  const html = renderToString(createElement(FilePickers, {
    groups: GROUPS_3, sources: SOURCES, picks: {}, busy: true,
    openKey: null, onOpenChange: () => {}, onToggle: () => {}, onClearGroup: () => {},
    hint: null,
  }));
  must(html.includes('disabled=""'), 'buttons not disabled');
});

// 无提示语：不渲染行尾 span
run('no-hint', () => {
  const html = renderToString(createElement(FilePickers, {
    groups: GROUPS_3, sources: {}, picks: {}, busy: false,
    openKey: null, onOpenChange: () => {}, onToggle: () => {}, onClearGroup: () => {},
    hint: null,
  }));
  must(!html.includes('align-self'), 'unexpected hint span');
});

console.log(fail === 0 ? 'SSR SMOKE PASS' : 'SSR SMOKE FAIL');
process.exit(fail === 0 ? 0 : 1);
`;
writeFileSync('frontend/.ssr-smoke-file-pickers.jsx', entry);
execSync('npx esbuild frontend/.ssr-smoke-file-pickers.jsx --bundle --platform=node --outfile=frontend/.ssr-smoke-file-pickers.cjs --jsx=automatic --loader:.js=jsx --external:react --external:react-dom --external:react/jsx-runtime', { stdio: 'inherit', cwd: 'D:/CaseMindPilot' });
execSync('node frontend/.ssr-smoke-file-pickers.cjs', { stdio: 'inherit', cwd: 'D:/CaseMindPilot' });
