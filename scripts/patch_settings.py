import sys
sys.stdout.reconfigure(encoding='utf-8')

path = r'D:\CaseMindPilot\frontend\src\pages\Settings.jsx'
with open(path, 'r', encoding='utf-8') as f:
    content = f.read()

# Insert the new ATP feature entry right before the closing ].map
insert_line = '''              { key: 'enable_aitestpilot', label: 'AI 自动化测试模块',
                desc: '开启后侧边栏出现自动化测试分组，包含需求管理、用例管理、执行管理、Bug管理、报告中心、视觉基线、回归推荐和测试助手。', },
'''

target = "            ].map(f => ("
content = content.replace(target, insert_line + target)

with open(path, 'w', encoding='utf-8') as f:
    f.write(content)
print('Settings.jsx patched successfully')
