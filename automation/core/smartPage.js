const { JsonCapture } = require('./capture');
const {
  buildMapping,
  collectDomSnapshot,
  MappingError
} = require('./mapping');
const { Executor } = require('./executor');

class SmartPageError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = 'SmartPageError';
    this.details = details;
  }
}

class SmartPage {
  constructor(page, options = {}) {
    this.page = page;
    this.capture = new JsonCapture(options.capture);
    this.executor = new Executor(page, options.executor);
    this.executor.setNetworkObserver(() => this.capture.getEntries().length);
    this.mapping = null;
    this._generatedMethodNames = [];
    this.capture.attach(page);
  }

  async sync() {
    await this.executor.waitReady();
    const domSnapshot = await collectDomSnapshot(this.page);
    this.mapping = buildMapping({
      schemaEntries: this.capture.getEntries(),
      domSnapshot
    });
    this._mountActionMethods();
    return this.mapping;
  }

  async refreshMapping() {
    return await this.sync();
  }

  async ensureMapping({ force = false } = {}) {
    if (force || !this.mapping) {
      return await this.sync();
    }
    return this.mapping;
  }

  async clickByLabel(label) {
    const mapping = this._requireMapping();
    const action = mapping.describeAction(label);
    return await this.executor.clickTarget(action);
  }

  async clickFooterAction(label) {
    const mapping = this._requireMapping();
    const action = mapping.getFooterAction(label);
    return await this.executor.clickTarget(this._targetFromResolvedAction(action));
  }

  async click(label) {
    return await this.clickByLabel(label);
  }

  async fill(name, value) {
    const mapping = this._requireMapping();
    const field = mapping.describeField(name);
    return await this.executor.fillTarget(field, value);
  }

  explainField(name) {
    const mapping = this._requireMapping();
    return mapping.describeField(name);
  }

  explainAction(label, options = {}) {
    const mapping = this._requireMapping();
    return mapping.describeAction(label, options);
  }

  explainTab(name) {
    const mapping = this._requireMapping();
    return mapping.describeTab(name);
  }

  explainStep(name) {
    const mapping = this._requireMapping();
    return mapping.describeStep(name);
  }

  async switchTab(name, { refreshMapping = true } = {}) {
    const mapping = this._requireMapping();
    const decision = await this.executor.clickTarget(mapping.describeTab(name));
    if (refreshMapping) {
      await this.sync();
    }
    return decision;
  }

  async switchStep(name, { refreshMapping = true } = {}) {
    const mapping = this._requireMapping();
    const decision = await this.executor.clickTarget(mapping.describeStep(name));
    if (refreshMapping) {
      await this.sync();
    }
    return decision;
  }

  getDecisionLog() {
    return this.executor.getDecisionLog();
  }

  clearDecisionLog() {
    this.executor.clearDecisionLog();
  }

  listGeneratedMethods() {
    return [...this._generatedMethodNames];
  }

  _requireMapping() {
    if (!this.mapping) {
      throw new SmartPageError('SmartPage mapping is not initialized. Call await smartPage.sync() first.');
    }
    return this.mapping;
  }

  _mountActionMethods() {
    for (const methodName of this._generatedMethodNames) {
      delete this[methodName];
    }
    this._generatedMethodNames = [];

    const generated = [];
    const usedNames = new Set(Object.getOwnPropertyNames(SmartPage.prototype));

    for (const action of this.mapping.listVisibleEnabledActions()) {
      let methodName = action.methodName;
      let sequence = 2;

      while (usedNames.has(methodName) || typeof this[methodName] === 'function') {
        methodName = `${action.methodName}${sequence}`;
        sequence += 1;
      }

      this[methodName] = async () => {
        await this.executor.clickTarget(this._targetFromResolvedAction(action));
      };

      this._generatedMethodNames.push(methodName);
      usedNames.add(methodName);
      generated.push(`${methodName} -> ${action.label}`);
    }

    console.log('[SmartPage] generated methods:');
    for (const line of generated) {
      console.log(`- ${line}`);
    }
  }

  _targetFromResolvedAction(action) {
    return {
      semanticType: 'action',
      stableKey: action.stableKey,
      label: action.label,
      fieldid: action.fieldid,
      behaviorType: action.behaviorType || 'button',
      tagName: action.tagName || '',
      role: action.role || '',
      className: action.className || '',
      actionRole: action.actionRole || 'generic',
      confidence: action.confidence || 0,
      reasoning: action.reasoning || []
    };
  }
}

module.exports = {
  SmartPage,
  SmartPageError,
  MappingError
};
