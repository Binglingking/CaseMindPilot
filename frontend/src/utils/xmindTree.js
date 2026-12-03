// XMind 思维导图 markdown 解析 / 序列化工具（bug单#16 在线编辑）。
// 解析逻辑与 XMindTree.jsx 原内联实现完全一致（编辑器与展示共用，保证所见即所得）；
// 序列化约定与后端 xmind_pack_service.parse_xmind_md 兼容：
//   深度 1-3 → `#` / `##` / `###`，深度 ≥4 → `- ` 列表、每层 2 空格缩进。

// 把 markdown 解析为顶层节点森林 [{name, children, path}]
export function parseForest(md) {
  const roots = [];
  // stack 元素：{level, node}；level 与 XMindTree 语义一致：标题=井号数，列表=7+缩进/2
  const stack = [];
  const lines = (md || '').split(/\r?\n/);
  let seq = 0;
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, '');
    if (!line.trim()) continue;
    let level = 0, name = '';
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      level = h[1].length;
      name = h[2].trim();
    } else {
      const b = line.match(/^(\s*)[-*]\s+(.*)$/);
      if (!b) continue;
      const indent = b[1].replace(/\t/g, '  ').length;
      level = 6 + Math.floor(indent / 2) + 1;
      name = b[2].trim();
    }
    if (!name) continue;
    while (stack.length && stack[stack.length - 1].level >= level) stack.pop();
    const parent = stack.length ? stack[stack.length - 1].node : null;
    const path = parent ? `${parent.path}/${seq++}` : `${seq++}`;
    const node = { name, children: [], path };
    if (parent) parent.children.push(node);
    else roots.push(node);
    stack.push({ level, node });
  }
  return roots;
}

// XMindTree 展示用：单顶层节点时直接返回该节点，否则合成 Root
export function parseMarkdown(md) {
  const roots = parseForest(md);
  return roots.length === 1
    ? roots[0]
    : { name: 'Root', children: roots, path: 'root' };
}

export function collectPaths(node, out = []) {
  if (node.children && node.children.length > 0) {
    out.push(node.path);
    node.children.forEach(c => collectPaths(c, out));
  }
  return out;
}

// 清洗节点名：去首尾空白与 markdown 修饰，防止把行结构写坏
function cleanName(s) {
  return String(s || '')
    .replace(/^[#>\-\s]+/, '')
    .replace(/\|/g, '｜')
    .trim();
}

// 森林 → markdown。深度 1-3 用标题，≥4 用 2 空格缩进列表
export function serializeForest(roots) {
  const lines = [];
  function walk(node, depth) {
    const name = cleanName(node.name) || '未命名节点';
    if (depth <= 3) {
      lines.push(`${'#'.repeat(depth)} ${name}`);
    } else {
      lines.push(`${'  '.repeat(depth - 4)}- ${name}`);
    }
    (node.children || []).forEach(c => walk(c, depth + 1));
  }
  roots.forEach(r => walk(r, 1));
  return lines.join('\n') + '\n';
}