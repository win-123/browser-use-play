const { test, expect } = require('@playwright/test');
const { SmartPage } = require('./core/smartPage');

const appHtml = `
<!DOCTYPE html>
<html lang="zh-CN">
  <head>
    <meta charset="UTF-8" />
    <title>SmartPage Demo</title>
  </head>
  <body>
    <div class="form-item">
      <label>申请金额</label>
      <div fieldid="runtime_pay_91827">
        <input fieldid="runtime_pay_91827" type="text" />
      </div>
    </div>

    <div class="form-item">
      <label>申请摘要</label>
      <div fieldid="runtime_summary_55210">
        <textarea fieldid="runtime_summary_55210"></textarea>
      </div>
    </div>

    <div class="toolbar">
      <button fieldid="runtime_save_add_3001" class="btn primary">保存并新增</button>
    </div>

    <div id="status">idle</div>

    <script>
      const saveButton = document.querySelector('[fieldid="runtime_save_add_3001"]');
      saveButton.addEventListener('click', () => {
        document.getElementById('status').textContent = 'saved';
      });

      window.__schemasLoaded = false;
      Promise.all([
        fetch('/api/matchingTemplate'),
        fetch('/api/btnSource')
      ]).then(() => {
        window.__schemasLoaded = true;
      });
    </script>
  </body>
</html>
`;

const matchingTemplatePayload = {
  data: {
    uidata: [
      {
        nodeType: 'page',
        children: [
          {
            nodeType: 'formItem',
            dataField: 'payAppAmt',
            label: '申请金额',
            name: 'mb_form_1_payAppAmt'
          },
          {
            nodeType: 'formItem',
            dataField: 'useDesSelect',
            label: '申请摘要',
            name: 'mb_form_1_useDesSelect_input'
          },
          {
            nodeType: 'leafItem',
            label: '保存并新增',
            name: 'saveAdd',
            divCode: 'btnSaveAdd'
          }
        ]
      }
    ]
  }
};

const btnSourcePayload = {
  data: {
    btnSource: [
      {
        label: '保存并新增',
        name: 'saveAdd',
        divCode: 'btnSaveAdd',
        bVisible: 1,
        bEnable: 1
      }
    ]
  }
};

test('SmartPage captures schema, builds mapping, and executes by fieldid only', async ({ page }) => {
  await page.route('http://smart-page.local/app', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/html; charset=utf-8',
      body: appHtml
    });
  });

  await page.route('http://smart-page.local/api/matchingTemplate', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(matchingTemplatePayload)
    });
  });

  await page.route('http://smart-page.local/api/btnSource', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(btnSourcePayload)
    });
  });

  const smartPage = new SmartPage(page);

  await page.goto('http://smart-page.local/app');
  await page.waitForFunction(() => window.__schemasLoaded === true);
  await page.waitForTimeout(100);

  await smartPage.sync();

  expect(typeof smartPage.saveAndAdd).toBe('function');

  await smartPage.fill('申请金额', '3.67');
  await smartPage.fill('申请摘要', 'AI测试摘要');
  await smartPage.saveAndAdd();

  await expect(page.locator('[fieldid="runtime_pay_91827"] input')).toHaveValue('3.67');
  await expect(page.locator('[fieldid="runtime_summary_55210"] textarea')).toHaveValue('AI测试摘要');
  await expect(page.locator('#status')).toHaveText('saved');
});

test('SmartPage supports tabs, steps, footer actions, and decision logs', async ({ page }) => {
  const html = `
  <!DOCTYPE html>
  <html lang="zh-CN">
    <body>
      <div role="tab" fieldid="tab-basic_tab" aria-selected="true">基本信息</div>
      <div class="wui-steps-item active" fieldid="runtime_step_submit">待提交</div>
      <div class="toolbar">
        <button fieldid="runtime_btn_save" class="btn primary">保存</button>
      </div>
      <div id="status">idle</div>
      <script>
        document.querySelector('[fieldid="tab-basic_tab"]').addEventListener('click', () => {
          document.getElementById('status').textContent = 'tab';
        });
        document.querySelector('[fieldid="runtime_step_submit"]').addEventListener('click', () => {
          document.getElementById('status').textContent = 'step';
        });
        document.querySelector('[fieldid="runtime_btn_save"]').addEventListener('click', () => {
          document.getElementById('status').textContent = 'saved';
        });
        window.__schemasLoaded = false;
        Promise.all([
          fetch('/api/matchingTemplate-tabs'),
          fetch('/api/btnSource-tabs')
        ]).then(() => {
          window.__schemasLoaded = true;
        });
      </script>
    </body>
  </html>
  `;

  const tabsPayload = {
    data: {
      uidata: [
        {
          nodeType: 'page',
          children: [
            {
              nodeType: 'tabs',
              name: 'LCDTabs',
              children: [
                {
                  nodeType: 'card',
                  divCode: 'tab-basic',
                  label: '基本信息'
                }
              ]
            },
            {
              name: 'YDFStepsNext',
              children: [
                {
                  label: '待提交',
                  stepValue: 'submitTab',
                  stepcode: '02',
                  divCode: 'submitTab'
                }
              ]
            },
            {
              nodeType: 'toolbar',
              label: '按钮工具栏',
              children: [
                {
                  nodeType: 'leafItem',
                  label: '保存',
                  name: 'saveAction',
                  divCode: 'btnSave',
                  hide: 0
                }
              ]
            }
          ]
        }
      ]
    }
  };

  const footerPayload = {
    data: {
      btnSource: [
        {
          label: '保存',
          name: 'saveAction',
          divCode: 'btnSave',
          bVisible: 1,
          bEnable: 1
        }
      ]
    }
  };

  await page.route('http://smart-page.local/tabs', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/html; charset=utf-8',
      body: html
    });
  });

  await page.route('http://smart-page.local/api/matchingTemplate-tabs', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(tabsPayload)
    });
  });

  await page.route('http://smart-page.local/api/btnSource-tabs', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(footerPayload)
    });
  });

  const smartPage = new SmartPage(page);

  await page.goto('http://smart-page.local/tabs');
  await page.waitForFunction(() => window.__schemasLoaded === true);
  await page.waitForTimeout(100);

  await smartPage.sync();

  expect(smartPage.explainTab('基本信息').fieldid).toBe('tab-basic_tab');
  expect(smartPage.explainStep('待提交').fieldid).toBe('runtime_step_submit');

  await smartPage.switchTab('基本信息', { refreshMapping: false });
  await expect(page.locator('#status')).toHaveText('tab');

  await smartPage.switchStep('待提交', { refreshMapping: false });
  await expect(page.locator('#status')).toHaveText('step');

  await smartPage.clickFooterAction('保存');
  await expect(page.locator('#status')).toHaveText('saved');

  const decisions = smartPage.getDecisionLog();
  expect(decisions.map((item) => item.contract)).toEqual(['tab_switch', 'step_switch', 'direct_action']);
});

test('SmartPage footer action uses resolved target instead of re-resolving same-label step action', async ({ page }) => {
  const html = `
  <!DOCTYPE html>
  <html lang="zh-CN">
    <body>
      <div class="wui-steps-item active" fieldid="runtime_step_submit">待提交</div>
      <div class="toolbar">
        <button fieldid="btnSaveFooter" class="btn primary">保存</button>
        <button fieldid="btnSaveStep" class="btn secondary">保存</button>
      </div>
      <div id="status">idle</div>
      <script>
        document.querySelector('[fieldid="btnSaveFooter"]').addEventListener('click', () => {
          document.getElementById('status').textContent = 'footer';
        });
        document.querySelector('[fieldid="btnSaveStep"]').addEventListener('click', () => {
          document.getElementById('status').textContent = 'step-action';
        });
        window.__schemasLoaded = false;
        Promise.all([
          fetch('/api/matchingTemplate-footer-precise'),
          fetch('/api/btnSource-footer-precise')
        ]).then(() => {
          window.__schemasLoaded = true;
        });
      </script>
    </body>
  </html>
  `;

  const payload = {
    data: {
      uidata: [
        {
          nodeType: 'page',
          children: [
            {
              name: 'YDFStepsNext',
              children: [
                {
                  label: '待提交',
                  stepValue: 'submitTab',
                  stepcode: '02',
                  divCode: 'submitTab'
                }
              ]
            },
            {
              nodeType: 'toolbar',
              label: '按钮工具栏',
              children: [
                {
                  nodeType: 'leafItem',
                  label: '保存',
                  name: 'saveFooterAction',
                  divCode: 'btnSaveFooter',
                  hide: 0
                }
              ]
            }
          ]
        }
      ],
      statustobtn: [
        {
          cCode: 'submitTab',
          cCondition: 'stepValue == "submitTab"',
          btnSource: [
            {
              label: '保存',
              name: 'saveStepAction',
              divCode: 'btnSaveStep',
              bVisible: 1,
              bEnable: 1
            }
          ]
        }
      ]
    }
  };

  await page.route('http://smart-page.local/footer-precise', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/html; charset=utf-8',
      body: html
    });
  });

  await page.route('http://smart-page.local/api/matchingTemplate-footer-precise', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(payload)
    });
  });

  await page.route('http://smart-page.local/api/btnSource-footer-precise', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ data: {} })
    });
  });

  const smartPage = new SmartPage(page);

  await page.goto('http://smart-page.local/footer-precise');
  await page.waitForFunction(() => window.__schemasLoaded === true);
  await page.waitForTimeout(100);

  await smartPage.sync();
  await smartPage.clickFooterAction('保存');

  await expect(page.locator('#status')).toHaveText('footer');
});
