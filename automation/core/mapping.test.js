const test = require('node:test');
const assert = require('node:assert/strict');

const { buildMapping, MappingConflictError } = require('./mapping');

test('mapping extracts tabs, steps, and footer actions', () => {
  const payload = {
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
      ],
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

  const snapshot = {
    fields: [],
    actions: [
      { fieldid: 'runtime_btn_save', text: '保存', tagName: 'button', role: 'button', className: 'wui-button' }
    ],
    tabs: [
      { fieldid: 'tab-basic_tab', text: '基本信息', nodeKey: 'tab-basic', active: true }
    ],
    steps: [
      { fieldid: 'runtime_step_submit', text: '待提交', nodeKey: 'submitTab', active: true }
    ]
  };

  const mapping = buildMapping({
    schemaEntries: [{ payload, source: 'fixture' }],
    domSnapshot: snapshot
  });

  assert.equal(mapping.describeTab('基本信息').fieldid, 'tab-basic_tab');
  assert.equal(mapping.describeStep('待提交').fieldid, 'runtime_step_submit');
  assert.equal(mapping.getFooterAction('保存').fieldid, 'runtime_btn_save');
  assert.deepEqual(mapping.listTabs().map((item) => item.label), ['基本信息']);
  assert.deepEqual(mapping.listSteps().map((item) => item.label), ['待提交']);
  assert.deepEqual(mapping.listFooterActions().map((item) => item.label), ['保存']);
});

test('mapping falls back to unique action lookup for footer action', () => {
  const payload = {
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

  const snapshot = {
    fields: [],
    actions: [
      { fieldid: 'runtime_btn_save', text: '保存', tagName: 'button', role: 'button', className: 'wui-button' }
    ]
  };

  const mapping = buildMapping({
    schemaEntries: [{ payload, source: 'fixture' }],
    domSnapshot: snapshot
  });

  assert.equal(mapping.getFooterAction('保存').fieldid, 'runtime_btn_save');
});

test('mapping resolves action variants by current step and row context', () => {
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
                },
                {
                  label: '已提交',
                  stepValue: 'approvedTab',
                  stepcode: '03',
                  divCode: 'approvedTab'
                }
              ]
            }
          ]
        }
      ],
      statustobtn: [
        {
          cCode: 'submitTab',
          cCondition: {
            items: [
              { l: 'stepValue', op: '==', r: 'submitTab' }
            ]
          },
          btnSource: [
            {
              label: '提交',
              name: 'submitAction',
              divCode: 'btnSubmit',
              bVisible: 1,
              bEnable: 1
            }
          ]
        },
        {
          cCode: 'submitTab',
          cCondition: {
            items: [
              { l: 'stepValue', op: '==', r: 'submitTab' },
              { l: 'bg_table.billStatus', op: '==', r: '53' }
            ]
          },
          btnSource: [
            {
              label: '撤回',
              name: 'withdrawAction',
              divCode: 'btnWithdraw',
              bVisible: 1,
              bEnable: 1
            }
          ]
        },
        {
          cCode: 'approvedTab',
          cCondition: {
            items: [
              { l: 'stepValue', op: '==', r: 'approvedTab' }
            ]
          },
          btnSource: [
            {
              label: '审核',
              name: 'approveAction',
              divCode: 'btnApprove',
              bVisible: 1,
              bEnable: 1
            }
          ]
        }
      ]
    }
  };

  const snapshot = {
    fields: [],
    actions: [
      { fieldid: 'runtime_btn_submit', text: '提交', tagName: 'button', role: 'button', className: 'wui-button' },
      { fieldid: 'runtime_btn_withdraw', text: '撤回', tagName: 'button', role: 'button', className: 'wui-button' },
      { fieldid: 'runtime_btn_approve', text: '审核', tagName: 'button', role: 'button', className: 'wui-button' }
    ],
    steps: [
      { fieldid: 'runtime_step_submit', text: '待提交', nodeKey: 'submitTab', active: true },
      { fieldid: 'runtime_step_approved', text: '已提交', nodeKey: 'approvedTab', active: false }
    ]
  };

  const mapping = buildMapping({
    schemaEntries: [{ payload, source: 'fixture' }],
    domSnapshot: snapshot
  });

  assert.equal(mapping.getCurrentStep().label, '待提交');
  assert.deepEqual(
    mapping.listActionsForStep('待提交').map((item) => item.label),
    ['提交']
  );
  assert.deepEqual(
    mapping.listActionsForStep('待提交', {
      rowContext: { 'bg_table.billStatus': '53' }
    }).map((item) => item.label),
    ['提交', '撤回']
  );
  assert.equal(
    mapping.describeAction('撤回', {
      stepAlias: '待提交',
      rowContext: { 'bg_table.billStatus': '53' }
    }).fieldid,
    'runtime_btn_withdraw'
  );
  assert.deepEqual(
    mapping.listVisibleEnabledActions().map((item) => item.label),
    ['提交']
  );
});

test('mapping fails explicitly when action remains ambiguous after context filtering', () => {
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
            }
          ]
        }
      ],
      statustobtn: [
        {
          cCode: 'submitTab',
          cCondition: {
            items: [
              { l: 'stepValue', op: '==', r: 'submitTab' },
              { l: 'bg_table.billStatus', op: '==', r: '53' }
            ]
          },
          btnSource: [
            {
              label: '撤回',
              name: 'withdrawActionA',
              divCode: 'btnWithdrawA',
              bVisible: 1,
              bEnable: 1
            }
          ]
        },
        {
          cCode: 'submitTab',
          cCondition: {
            items: [
              { l: 'stepValue', op: '==', r: 'submitTab' },
              { l: 'bg_table.billStatus', op: '==', r: '53' }
            ]
          },
          btnSource: [
            {
              label: '撤回',
              name: 'withdrawActionB',
              divCode: 'btnWithdrawB',
              bVisible: 1,
              bEnable: 1
            }
          ]
        }
      ]
    }
  };

  const snapshot = {
    fields: [],
    actions: [
      { fieldid: 'btnWithdrawA', text: '撤回', tagName: 'button', role: 'button', className: 'wui-button' },
      { fieldid: 'btnWithdrawB', text: '撤回', tagName: 'button', role: 'button', className: 'wui-button' }
    ],
    steps: [
      { fieldid: 'runtime_step_submit', text: '待提交', nodeKey: 'submitTab', active: true }
    ]
  };

  const mapping = buildMapping({
    schemaEntries: [{ payload, source: 'fixture' }],
    domSnapshot: snapshot
  });

  assert.throws(
    () => mapping.describeAction('撤回', {
      stepAlias: '待提交',
      rowContext: { 'bg_table.billStatus': '53' }
    }),
    (error) => error instanceof MappingConflictError && /ambiguous/i.test(error.message)
  );
});
