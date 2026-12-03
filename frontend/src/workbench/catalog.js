import { Bug, ChartNoAxesColumnIncreasing, CirclePlay, Code2, FilePlus2, Files, FileUp, Folder, FolderPlus, History, Layers, LayoutGrid, ListChecks, MonitorCheck, Sparkles, TriangleAlert, Workflow } from 'lucide-react';

const shortcut = (id, title, description, icon, tone, to, state, project = true) => ({ id, title, description, icon, tone, to, state, project });

export const SHORTCUT_GROUPS = [
  { title: '目录管理', items: [
    shortcut('upload-docs', '上传需求文档', '定位到需求文档上传区域', FileUp, 'blue', '/folders', { focus: 'upload-documents' }),
    shortcut('register-folder', '添加本地目录', '展开目录登记表单', FolderPlus, 'blue', '/folders', { focus: 'register-folder' }),
    shortcut('legacy-cases', '查看历史用例资料', '打开目录的历史用例页签', Files, 'violet', '/folders', { directoryTab: 'cases' }),
    shortcut('legacy-mindmaps', '查看历史 XMind 资料', '打开目录的历史 XMind 页签', Workflow, 'green', '/folders', { directoryTab: 'xmind' }),
  ] },
  { title: '记忆面板', items: [
    shortcut('memory-build', '构建 AI 记忆', '定位到构建选项，不立即启动', Layers, 'violet', '/memory', { focus: 'memory-build' }),
    shortcut('memory-versions', '查看记忆版本', '打开版本历史，不执行恢复', History, 'blue', '/memory', { memoryTab: 'versions' }),
    shortcut('memory-builds', '查看记忆构建历史', '查看以前的构建记录及结果', History, 'blue', '/memory', { memoryTab: 'builds' }),
  ] },
  { title: 'AI 对话', items: [
    shortcut('ai-chat', 'AI 对话', '打开项目对话', Sparkles, 'violet', '/chat'),
    shortcut('ai-testcase', 'AI 生成测试用例', '打开生成测试用例模式，不发送消息', FilePlus2, 'violet', '/chat', { chatMode: 'testcase' }),
    shortcut('ai-requirements', 'AI 需求分析', '打开需求分析模式，不发送消息', Sparkles, 'violet', '/chat', { chatMode: 'req_analysis' }),
    shortcut('ai-mindmap', 'AI 生成 XMind', '打开生成 XMind 模式，不发送消息', Workflow, 'violet', '/chat', { chatMode: 'xmind' }),
  ] },
  { title: 'AI 用例库', items: [
    shortcut('results-cases', '查看生成的测试用例', '在用例库筛选测试用例产出', ListChecks, 'green', '/results', { outputFilter: 'testcase' }),
    shortcut('results-requirements', '查看需求分析结果', '在用例库筛选需求分析产出', Files, 'blue', '/results', { outputFilter: 'req_analysis' }),
    shortcut('results-mindmaps', '查看生成的 XMind', '在用例库筛选 XMind 产出', Workflow, 'violet', '/results', { outputFilter: 'xmind' }),
    shortcut('results-batches', '查看生成批次', '打开用例库的批次文件夹', Folder, 'amber', '/results', { outputFilter: 'batch' }),
  ] },
  { title: '项目', items: [
    shortcut('projects', '项目管理', '选择项目或维护测试环境', Folder, 'blue', '/projects', undefined, false),
    shortcut('project-new', '新建项目', '打开项目创建表单', FolderPlus, 'blue', '/projects', { create: 'project' }, false),
  ] },
  { title: '用例与场景', items: [
    shortcut('web-new', '新建 WebUI 用例', '打开手工用例创建表单', FilePlus2, 'violet', '/atp/web-cases', { create: 'web' }),
    shortcut('web-record', '录制用例', '打开录制用例的创建表单', MonitorCheck, 'violet', '/atp/web-cases', { create: 'record' }),
    shortcut('api-new', '新建 API 用例', '打开接口用例创建表单', Code2, 'green', '/atp/api-cases', { create: 'api' }),
    shortcut('api-import', '导入接口文档', '打开 OpenAPI / Swagger 导入', FileUp, 'green', '/atp/api-cases', { create: 'api-spec' }),
    shortcut('scenario-new', '新建场景', '打开场景编排表单', Workflow, 'green', '/atp/scenarios', { create: 'scenario' }),
    shortcut('debug', '调试用例', '进入调试页，选择单条用例', ListChecks, 'violet', '/atp/debug'),
  ] },
  { title: '执行与质量', items: [
    shortcut('executions', '查看执行', '查看执行进度和历史记录', CirclePlay, 'blue', '/atp/executions'),
    shortcut('run-new', '创建临时执行', '打开临时执行表单，不立即运行', CirclePlay, 'blue', '/atp/executions', { create: 'run' }),
    shortcut('reports', '查看报告', '查看执行证据和质量结论', ChartNoAxesColumnIncreasing, 'amber', '/atp/reports'),
    shortcut('report-new', '生成终版报告', '打开汇总表单，不立即生成', FilePlus2, 'amber', '/atp/reports', { create: 'final-report' }),
    shortcut('bugs', '处理缺陷', '查看缺陷清单和复验状态', Bug, 'red', '/atp/bugs'),
    shortcut('regression', '回归推荐', '查看建议回归的用例', ListChecks, 'green', '/atp/regression'),
  ] },
  { title: '测试协作', items: [
    shortcut('test-assistant', '打开测试助手', '查询测试数据或梳理失败原因', Sparkles, 'violet', '/atp/chat'),
  ] },
];

export const SHORTCUTS = SHORTCUT_GROUPS.flatMap(group => group.items);
export const SHORTCUT_BY_ID = new Map(SHORTCUTS.map(item => [item.id, item]));
export const KNOWLEDGE_SHORTCUTS = ['upload-docs', 'memory-build', 'ai-testcase', 'results-cases'];

// Each value is a view or mode already supported by its business component.
export const TOOL_GROUPS = [
  { id: 'folders', title: '目录管理', icon: Folder, to: '/folders', tools: [
    ['upload-docs', '上传文档', 'upload'], ['register-folder', '登记目录', 'register'], ['browse-docs', '浏览文档', 'browse'],
  ] },
  { id: 'memory', title: '记忆面板', icon: Layers, to: '/memory', tools: [
    ['memory-build', '构建记忆', 'build'], ['memory-content', '当前记忆', 'memory'], ['memory-versions', '版本历史', 'versions'], ['memory-builds', '构建历史', 'builds'],
  ] },
  { id: 'chat', title: 'AI 对话', icon: Sparkles, to: '/chat', tools: [
    ['ai-chat', '项目问答', 'qa'], ['ai-testcase', '生成测试用例', 'testcase'], ['ai-requirements', '需求分析', 'req_analysis'], ['ai-mindmap', '生成 XMind', 'xmind'], ['ai-review', '用例评审', 'case_review'],
  ] },
  { id: 'results', title: 'AI 用例库', icon: Files, to: '/results', tools: [
    ['results-cases', '测试用例', 'testcase'], ['results-mindmaps', 'XMind', 'xmind'], ['results-requirements', '需求分析 PDF', 'req_analysis'], ['results-batches', '生成批次', 'batch'],
  ] },
].map(group => ({ ...group, tools: group.tools.map(([id, title, view]) => ({ id, title, view, group: group.id })) }));

export const TOOL_BY_ID = new Map(TOOL_GROUPS.flatMap(group => group.tools.map(tool => [tool.id, tool])));
export const DEFAULT_TOOLS = ['upload-docs', 'register-folder', 'browse-docs', 'memory-build', 'memory-versions', 'ai-chat', 'ai-testcase', 'results-cases', 'results-mindmaps'];

export const WIDGET_SLOTS = [
  { id: 'top', title: '顶部' }, { id: 'main', title: '主栏' }, { id: 'side', title: '辅助栏' },
];

export const WIDGETS = [
  { id: 'knowledge', slot: 'top', title: '常用工作区', description: '直接处理项目文档、记忆、对话和用例产出', icon: Layers, tone: 'blue' },
  { id: 'welcome', slot: 'top', title: '欢迎区', description: '品牌主视觉和排在最前的两个快捷操作', icon: LayoutGrid, tone: 'blue' },
  { id: 'metrics', slot: 'top', title: '项目指标', description: 'WebUI / API 用例、场景和执行通过率', icon: ChartNoAxesColumnIncreasing, tone: 'blue' },
  { id: 'recent-runs', slot: 'main', title: '最近执行', description: '最近的运行、进度和结果', icon: CirclePlay, tone: 'blue' },
  { id: 'risk', slot: 'main', title: '风险概览', description: '风险评分、高风险用例和模块', icon: TriangleAlert, tone: 'amber', flag: 'enable_atp_risk_driven' },
  { id: 'recent-reports', slot: 'main', title: '最近报告', description: '直接打开最近生成的执行报告', icon: ChartNoAxesColumnIncreasing, tone: 'amber' },
  { id: 'assistant', slot: 'side', title: 'AI 测试助手', description: '进入测试助手的入口与提问提示', icon: Sparkles, tone: 'violet' },
  { id: 'shortcuts', slot: 'side', title: '快捷操作', description: '在工作台展示你选择的快捷入口', icon: ListChecks, tone: 'blue' },
  { id: 'pending-bugs', slot: 'side', title: '待处理缺陷', description: '尚未处理、待复验或已重开的 Bug', icon: Bug, tone: 'red' },
];

export const WIDGET_BY_ID = new Map(WIDGETS.map(item => [item.id, item]));

export function widgetAvailable(widget, flags) {
  return !widget.flag || Boolean(flags?.[widget.flag]);
}

export function shortcutDestination(item, project) {
  return item.project && !project ? { to: '/projects' } : { to: item.to, state: item.state };
}
