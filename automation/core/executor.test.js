const test = require('node:test');
const assert = require('node:assert/strict');

const { Executor, ExecutorError } = require('./executor');

class FakeNode {
  constructor(page, name, options = {}) {
    this.page = page;
    this.name = name;
    this.text = options.text || '';
    this.tagName = options.tagName || 'div';
    this.value = options.value || '';
    this.visible = options.visible !== false;
    this.attrs = options.attrs || {};
    this.children = {};
    this.onClick = null;
  }

  add(selector, ...nodes) {
    this.children[selector] = nodes;
    return this;
  }
}

class FakeLocator {
  constructor(page, nodes) {
    this.page = page;
    this.nodes = nodes;
  }

  nth(index) {
    if (index < 0 || index >= this.nodes.length) {
      return new FakeLocator(this.page, []);
    }
    return new FakeLocator(this.page, [this.nodes[index]]);
  }

  locator(selector) {
    const nested = [];
    for (const node of this.nodes) {
      nested.push(...(node.children[selector] || []));
    }
    return new FakeLocator(this.page, nested);
  }

  async count() {
    return this.nodes.length;
  }

  async isVisible() {
    return this.nodes.length === 1 && this.nodes[0].visible;
  }

  async click() {
    const node = this._single();
    this.page.clicked.push(node.name);
    if (typeof node.onClick === 'function') {
      node.onClick();
    }
  }

  async fill(value) {
    const node = this._single();
    node.value = String(value);
    this.page.filled.push([node.name, String(value)]);
  }

  async evaluate(fn) {
    const node = this._single();
    const element = {
      tagName: String(node.tagName || '').toUpperCase(),
      value: node.value,
      textContent: node.text,
      getAttribute: (name) => {
        if (name === 'value') {
          return node.value;
        }
        return node.attrs[name] || null;
      }
    };
    return fn(element);
  }

  async innerText() {
    return this._single().text;
  }

  async textContent() {
    return this._single().text;
  }

  async getAttribute(name) {
    const node = this._single();
    if (name === 'value') {
      return node.value;
    }
    return node.attrs[name] || null;
  }

  async selectOption(option) {
    const node = this._single();
    node.value = String(option.label || option.value || option);
    this.page.selected.push([node.name, node.value]);
  }

  _single() {
    assert.equal(this.nodes.length, 1, `expected single node, got ${this.nodes.length}`);
    return this.nodes[0];
  }
}

class FakePage {
  constructor() {
    this.selectorMap = {};
    this.clicked = [];
    this.filled = [];
    this.selected = [];
  }

  locator(selector) {
    return new FakeLocator(this, [...(this.selectorMap[selector] || [])]);
  }

  async waitForLoadState() {
    return null;
  }

  async waitForTimeout() {
    return null;
  }
}

class ObservationExecutor extends Executor {
  constructor(page, observations) {
    super(page, { timeout: 10 });
    this.observations = [...observations];
    this.last = observations[observations.length - 1];
  }

  async _observeRuntime() {
    if (this.observations.length > 0) {
      return this.observations.shift();
    }
    return this.last;
  }
}

function obs({ dialogs = 0, menus = 0, listboxes = 0, tables = 0, trees = 0 } = {}) {
  return {
    url: '',
    visibleDialogs: dialogs,
    visibleMenus: menus,
    visibleListboxes: listboxes,
    visibleOverlays: 0,
    visibleTables: tables,
    visibleTreeNodes: trees,
    visibleInputs: 1,
    activeFieldid: '',
    activeRole: '',
    domSignature: '',
    networkEntries: 0
  };
}

test('executor searchable_select uses dialog table exact match', async () => {
  const page = new FakePage();
  const field = new FakeNode(page, 'field-input', { tagName: 'input' });
  const dialog = new FakeNode(page, 'dialog');
  const searchInput = new FakeNode(page, 'dialog-search', { tagName: 'input' });
  const row = new FakeNode(page, 'row-A', { text: 'CandidateA' });
  const confirm = new FakeNode(page, 'confirm', { text: '确定', tagName: 'button' });

  confirm.onClick = () => {
    dialog.visible = false;
    field.value = 'CandidateA';
  };

  dialog.add('input[type="search"]');
  dialog.add('input[type="text"]', searchInput);
  dialog.add('.wui-table-tbody tr', row);
  dialog.add('button', confirm);

  page.selectorMap = {
    'input[fieldid="runtime_field"]': [field],
    'input[fieldid="runtime_field_search_input"]': [],
    'input[fieldid="runtime_field_input"]': [],
    '[fieldid="runtime_field"] input': [],
    '.yy-modal-holder': [dialog],
    '#generalTransfer': [],
    '.wui-modal': [],
    '.ant-modal': [],
    '[role="dialog"]': []
  };

  const executor = new ObservationExecutor(page, [
    obs(),
    obs(),
    obs({ dialogs: 1, tables: 1 }),
    obs()
  ]);

  const decision = await executor.fillTarget({
    semanticType: 'field',
    stableKey: 'runtime_field',
    label: '收款人',
    fieldid: 'runtime_field',
    behaviorType: 'search_select',
    reasoning: []
  }, 'CandidateA');

  assert.equal(decision.contract, 'searchable_select');
  assert.equal(decision.strategy, 'dialog_table_exact_match');
  assert.deepEqual(page.clicked, ['field-input', 'row-A', 'confirm']);
  assert.equal(field.value, 'CandidateA');
});

test('executor tree_selector uses unique exact tree match', async () => {
  const page = new FakePage();
  const field = new FakeNode(page, 'tree-input', { tagName: 'input' });
  const dropdown = new FakeNode(page, 'dropdown');
  const treeNode = new FakeNode(page, 'tree-node', {
    text: 'TreeValue',
    attrs: { title: 'TreeValue' }
  });

  treeNode.onClick = () => {
    dropdown.visible = false;
    field.value = 'TreeValue';
  };

  dropdown.add('.wui-select-tree-title span[title]', treeNode);

  page.selectorMap = {
    'input[fieldid="tree_field"]': [field],
    'textarea[fieldid="tree_field"]': [],
    '[fieldid="tree_field"] input': [],
    '[fieldid="tree_field"] textarea': [],
    'select[fieldid="tree_field"]': [],
    '[fieldid="tree_field"] select': [],
    '.yy-modal-holder': [],
    '#generalTransfer': [],
    '.wui-modal': [],
    '.ant-modal': [],
    '[role="dialog"]': [],
    '.wui-select-dropdown:not(.wui-select-dropdown-hidden)': [dropdown],
    '[role="listbox"]': [],
    '.wui-dropdown-menu': [],
    '.ant-dropdown-menu': [],
    '[role="menu"]': []
  };

  const executor = new ObservationExecutor(page, [
    obs(),
    obs(),
    obs()
  ]);

  const decision = await executor.fillTarget({
    semanticType: 'field',
    stableKey: 'tree_field',
    label: '树节点',
    fieldid: 'tree_field',
    behaviorType: 'tree_selector',
    reasoning: []
  }, 'TreeValue');

  assert.equal(decision.contract, 'tree_selector');
  assert.equal(decision.strategy, 'tree_surface_exact_match');
  assert.deepEqual(page.clicked, ['tree-input', 'tree-node']);
  assert.equal(field.value, 'TreeValue');
});

test('executor table_filter fails on ambiguous exact rows', async () => {
  const page = new FakePage();
  const field = new FakeNode(page, 'table-field', { tagName: 'input' });
  const rowA = new FakeNode(page, 'row-1', { text: 'ExactRow' });
  const rowB = new FakeNode(page, 'row-2', { text: 'ExactRow' });

  page.selectorMap = {
    'input[fieldid="table_field"]': [field],
    'textarea[fieldid="table_field"]': [],
    '[fieldid="table_field"] input': [],
    '[fieldid="table_field"] textarea': [],
    'select[fieldid="table_field"]': [],
    '[fieldid="table_field"] select': [],
    '.yy-modal-holder': [],
    '#generalTransfer': [],
    '.wui-modal': [],
    '.ant-modal': [],
    '[role="dialog"]': [],
    '.wui-table-tbody tr': [rowA, rowB],
    'tbody tr': [],
    '[role="row"]': []
  };

  const executor = new ObservationExecutor(page, [
    obs(),
    obs()
  ]);

  await assert.rejects(
    executor.fillTarget({
      semanticType: 'field',
      stableKey: 'table_field',
      label: '列表参照',
      fieldid: 'table_field',
      behaviorType: 'table_filter',
      reasoning: []
    }, 'ExactRow'),
    (error) => {
      assert.ok(error instanceof ExecutorError);
      assert.match(String(error.message), /multiple exact matches/);
      return true;
    }
  );
});
