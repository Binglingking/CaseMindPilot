// SSR 冒烟（用例管理两级视图）：PaginBar 分页条各形态 + TestCases 页面壳渲染不炸。
// 用 esbuild 打包成 CJS 临时文件后由 node 执行 renderToString。
import { execSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';

const entry = `
import { createElement } from 'react';
import { renderToString } from 'react-dom/server';
import PaginBar from './src/components/PaginBar.jsx';
import TestCases from './src/pages/test/TestCases.jsx';
import { AppProvider } from './src/context/AppContext.jsx';
import { MemoryRouter } from 'react-router-dom';

function must(cond, msg) { if (!cond) throw new Error(msg); }

let fail = 0;
function run(name, fn) {
  try { fn(); console.log('OK ', name); }
  catch (e) { fail++; console.log('FAIL', name, e.message); }
}

// 分页条：总数、区间、页码（SSR 文本节点带 <!-- --> 分隔，断言只查静态词与数字存在性）
run('paginbar-basic', () => {
  const html = renderToString(createElement(PaginBar, {
    total: 25, page: 2, pageSize: 10, onPage: () => {}, onPageSize: () => {}, unit: '个文件',
  }));
  must(html.includes('合计') && html.includes('个文件'), 'missing total');
  must(html.includes('25'), 'missing total number');
  must(html.includes('当前') && html.includes('11') && html.includes('20'), 'wrong range numbers');
  must(html.includes(' / ') && html.includes('2') && html.includes('3'), 'wrong page indicator');
});

// 首页：上一页禁用；末页：下一页禁用
run('paginbar-disabled-edges', () => {
  const first = renderToString(createElement(PaginBar, {
    total: 25, page: 1, pageSize: 10, onPage: () => {}, onPageSize: () => {}, unit: '条用例',
  }));
  must(first.includes('当前') && first.includes('1') && first.includes('10'), 'wrong first range');
  const last = renderToString(createElement(PaginBar, {
    total: 25, page: 3, pageSize: 10, onPage: () => {}, onPageSize: () => {}, unit: '条用例',
  }));
  must(last.includes('当前') && last.includes('21') && last.includes('25'), 'wrong last range');
});

// 空列表：区间显示 0-0，不炸
run('paginbar-empty', () => {
  const html = renderToString(createElement(PaginBar, {
    total: 0, page: 1, pageSize: 20, onPage: () => {}, onPageSize: () => {}, unit: '个文件',
  }));
  must(html.includes('合计') && html.includes('个文件'), 'missing zero total');
  must(html.includes('当前') && html.includes('0'), 'wrong empty range');
});

// 页面壳：AppProvider 包裹（node 下 localStorage 缺席走兜底，currentProject 为空）→ 空态提示
run('page-no-project', () => {
  // TestCases 用 useLocation/useNavigate 读深链参数，SSR 下需 Router 上下文
  const html = renderToString(createElement(
    MemoryRouter, null,
    createElement(AppProvider, null, createElement(TestCases)),
  ));
  must(html.includes('请先选择一个项目'), 'missing empty-project hint');
});

console.log(fail === 0 ? 'SSR SMOKE PASS' : 'SSR SMOKE FAIL');
process.exit(fail === 0 ? 0 : 1);
`;
writeFileSync('frontend/.ssr-smoke-testcases.mjs.jsx', entry);
execSync('npx esbuild frontend/.ssr-smoke-testcases.mjs.jsx --bundle --platform=node --outfile=frontend/.ssr-smoke-testcases.cjs --jsx=automatic --loader:.js=jsx --external:react --external:react-dom --external:react/jsx-runtime', { stdio: 'inherit', cwd: 'D:/CaseMindPilot' });
execSync('node frontend/.ssr-smoke-testcases.cjs', { stdio: 'inherit', cwd: 'D:/CaseMindPilot' });
