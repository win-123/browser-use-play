class ExecutorError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = 'ExecutorError';
    this.details = details;
  }
}

class Executor {
  static DIALOG_SURFACE_SELECTORS = [
    '.yy-modal-holder',
    '#generalTransfer',
    '.wui-modal',
    '.ant-modal',
    '[role="dialog"]'
  ];

  static OPEN_SURFACE_SELECTORS = [
    '.wui-select-dropdown:not(.wui-select-dropdown-hidden)',
    '[role="listbox"]',
    '.wui-dropdown-menu',
    '.ant-dropdown-menu',
    '[role="menu"]'
  ];

  static SEARCH_INPUT_SELECTORS = [
    'input[type="search"]',
    'input[type="text"]',
    'textarea'
  ];

  static OPTION_SELECTORS = [
    '[role="option"]',
    '[aria-label]:not([aria-label=""])'
  ];

  static TREE_NODE_SELECTORS = [
    '.wui-select-tree-title span[title]',
    '.wui-tree-title',
    '.wui-select-tree-title',
    '[role="treeitem"]'
  ];

  static TABLE_ROW_SELECTORS = [
    '.wui-table-tbody tr',
    'tbody tr',
    '[role="row"]'
  ];

  static CONFIRM_BUTTON_SELECTORS = [
    'button',
    '[role="button"]',
    '.ant-btn',
    '.wui-btn',
    '.yy-btn'
  ];

  constructor(page, options = {}) {
    this.page = page;
    this.timeout = options.timeout || 5000;
    this.decisionLog = [];
    this.networkObserver = null;
  }

  async waitReady() {
    await this.page.waitForLoadState('domcontentloaded');
  }

  setNetworkObserver(observer) {
    this.networkObserver = observer;
  }

  async clickByFieldId(fieldid) {
    return await this.clickTarget({
      semanticType: 'generic',
      stableKey: fieldid,
      label: fieldid,
      fieldid,
      behaviorType: 'generic_clickable',
      reasoning: ['legacy fieldid-only execution path']
    });
  }

  async fillByFieldId(fieldid, value) {
    return await this.fillTarget({
      semanticType: 'field',
      stableKey: fieldid,
      label: fieldid,
      fieldid,
      behaviorType: 'text_input',
      reasoning: ['legacy fieldid-only fill path']
    }, value);
  }

  getDecisionLog() {
    return [...this.decisionLog];
  }

  clearDecisionLog() {
    this.decisionLog = [];
  }

  async clickTarget(target) {
    return await this._executeRuntimeLoop({ target, intent: 'click', value: null });
  }

  async fillTarget(target, value) {
    return await this._executeRuntimeLoop({ target, intent: 'fill', value });
  }

  async _executeRuntimeLoop({ target, intent, value }) {
    let lastError = null;

    for (let attempt = 1; attempt <= 2; attempt += 1) {
      const trace = [];
      const candidateBehavior = target.behaviorType || this._defaultBehaviorFor(target, intent);
      this._trace(trace, 'classify_candidate', 'classify component from matchTemplate as candidate only', {
        semanticType: target.semanticType,
        label: target.label,
        fieldid: target.fieldid,
        candidateBehavior
      });

      const before = await this._observeRuntime();
      this._trace(trace, 'observe_before', 'captured runtime state before probe', this._observationDict(before));

      try {
        const probeSelector = this._primaryProbeSelector(target, intent);
        const probeLocator = await this._resolveProtocolTarget([probeSelector]);
        this._trace(trace, 'probe', 'executing interaction probe', {
          intent,
          probeSelector,
          attempt
        });
        await this._runProbe({
          probeLocator,
          intent,
          candidateBehavior,
          value
        });
      } catch (error) {
        lastError = error;
        this._trace(trace, 'probe_failed', 'interaction probe failed', {
          error: String(error),
          attempt
        });
        if (attempt === 1) {
          continue;
        }
        throw new ExecutorError(`Runtime probe failed for ${target.label}: ${error}`, { cause: error });
      }

      const afterProbe = await this._observeRuntime();
      this._trace(trace, 'observe_after_probe', 'captured runtime state after probe', this._observationDict(afterProbe));

      const resolvedBehavior = this._refineBehavior({
        target,
        intent,
        candidateBehavior,
        before,
        after: afterProbe
      });
      this._trace(trace, 'reclassify', 're-classified component based on observed behavior', {
        candidateBehavior,
        resolvedBehavior
      });

      const contract = this._selectContract({ target, intent, behavior: resolvedBehavior });
      this._trace(trace, 'select_contract', 'selected deterministic execution contract', { contract });

      try {
        const { strategy, selectors } = await this._executeContract({
          target,
          intent,
          value,
          contract,
          resolvedBehavior,
          trace
        });
        const decision = {
          intent,
          semanticType: target.semanticType,
          label: target.label,
          fieldid: target.fieldid,
          candidateBehavior,
          resolvedBehavior,
          contract,
          strategy,
          selectors: [...selectors],
          reasoning: [...(target.reasoning || [])],
          attempt,
          success: true,
          trace: [...trace]
        };
        this.decisionLog.push(decision);
        return decision;
      } catch (error) {
        lastError = error;
        this._trace(trace, 'contract_failed', 'execution contract failed', {
          error: String(error),
          contract,
          attempt
        });
        if (attempt === 1) {
          this._trace(trace, 'retry', 're-probe and retry classification once', { attempt });
          continue;
        }
        const failure = {
          intent,
          semanticType: target.semanticType,
          label: target.label,
          fieldid: target.fieldid,
          candidateBehavior,
          resolvedBehavior,
          contract,
          strategy: 'failed',
          selectors: [],
          reasoning: [...(target.reasoning || [])],
          attempt,
          success: false,
          trace: [...trace]
        };
        this.decisionLog.push(failure);
        throw new ExecutorError(`Semantic execution failed explicitly for ${target.label}: ${error}`, { cause: error });
      }
    }

    throw new ExecutorError(`Semantic execution failed for ${target.label}: ${lastError}`);
  }

  async _executeContract({ target, intent, value, contract, resolvedBehavior, trace }) {
    if (intent === 'click') {
      if (['direct_action', 'tab_switch', 'step_switch', 'menuitem_select', 'open_surface'].includes(contract)) {
        this._trace(trace, 'execute_contract', 'probe already satisfied the click contract', { contract });
        return {
          strategy: contract,
          selectors: [this._primaryProbeSelector(target, intent)]
        };
      }
      throw new ExecutorError(`Unsupported click contract: ${contract}`);
    }

    if (intent !== 'fill') {
      throw new ExecutorError(`Unsupported intent: ${intent}`);
    }

    if (contract === 'input') {
      const selectors = this._buildFillSelectors(target.fieldid, resolvedBehavior);
      const locator = await this._resolveProtocolTarget(selectors);
      const normalized = String(value ?? '');
      this._trace(trace, 'execute_contract', 'executing input contract strictly', {
        contract,
        selectors,
        value: normalized
      });
      const tagName = await locator.evaluate((element) => element.tagName.toLowerCase());
      if (tagName === 'select') {
        try {
          await locator.selectOption({ label: normalized });
        } catch (_error) {
          await locator.selectOption({ value: normalized });
        }
      } else {
        await locator.fill(normalized, { timeout: this.timeout });
      }
      return { strategy: 'input', selectors };
    }

    if (contract === 'searchable_select') {
      return await this._executeSearchableSelectContract({ target, value, resolvedBehavior, trace });
    }
    if (contract === 'tree_selector') {
      return await this._executeTreeSelectorContract({ target, value, resolvedBehavior, trace });
    }
    if (contract === 'dialog_selector') {
      return await this._executeDialogSelectorContract({ target, value, resolvedBehavior, trace });
    }
    if (contract === 'table_filter') {
      return await this._executeTableFilterContract({ target, value, resolvedBehavior, trace });
    }

    throw new ExecutorError(`Unsupported fill contract: ${contract}`);
  }

  async _executeSearchableSelectContract({ target, value, resolvedBehavior, trace }) {
    const selectors = this._buildFillSelectors(target.fieldid, resolvedBehavior);
    const locator = await this._resolveProtocolTarget(selectors);
    const normalized = String(value ?? '');
    if (!this._normalizeMatchText(normalized)) {
      throw new ExecutorError('searchable-select requires a non-empty exact value');
    }

    this._trace(trace, 'execute_contract', 'executing searchable-select contract strictly', {
      contract: 'searchable_select',
      selectors,
      value: normalized
    });
    await locator.fill('', { timeout: this.timeout });
    await locator.fill(normalized, { timeout: this.timeout });
    await this.page.waitForTimeout(300);
    const afterFill = await this._observeRuntime();
    this._trace(trace, 'observe_after_fill', 'captured runtime state after typing', this._observationDict(afterFill));

    const currentValue = String(await locator.evaluate((el) => String(el.value || '').trim()) || '');
    const currentNorm = this._normalizeMatchText(currentValue);
    const expectedNorm = this._normalizeMatchText(normalized);

    if (expectedNorm && currentNorm.includes(expectedNorm) && afterFill.visibleDialogs === 0 && afterFill.visibleListboxes === 0 && afterFill.visibleMenus === 0) {
      return { strategy: 'searchable_select', selectors };
    }

    if (afterFill.visibleDialogs > 0) {
      if (afterFill.visibleTreeNodes > 0) {
        return await this._executeTreeSelectorContract({ target, value, resolvedBehavior: 'tree_selector', trace });
      }
      if (afterFill.visibleTables > 0) {
        return await this._executeTableFilterContract({ target, value, resolvedBehavior: 'table_filter', trace });
      }
      return await this._executeDialogSelectorContract({ target, value, resolvedBehavior: 'dialog_selector', trace });
    }

    if (afterFill.visibleTreeNodes > 0) {
      return await this._executeTreeSelectorContract({ target, value, resolvedBehavior: 'tree_selector', trace });
    }
    if (afterFill.visibleTables > 0) {
      return await this._executeTableFilterContract({ target, value, resolvedBehavior: 'table_filter', trace });
    }

    throw new ExecutorError('searchable-select remained ambiguous after typing');
  }

  async _executeTreeSelectorContract({ target, value, resolvedBehavior, trace }) {
    let surface = await this._resolveSurfaceRoot(Executor.DIALOG_SURFACE_SELECTORS, trace, 'tree selector dialog surface', true);
    const allowConfirm = Boolean(surface);
    if (!surface) {
      surface = await this._resolveSurfaceRoot(Executor.OPEN_SURFACE_SELECTORS, trace, 'tree selector open surface', false);
    }
    return await this._executeSurfaceExactMatch({
      strategy: allowConfirm ? 'dialog_tree_exact_match' : 'tree_surface_exact_match',
      root: surface,
      candidateSelectors: Executor.TREE_NODE_SELECTORS,
      value,
      target,
      resolvedBehavior,
      trace,
      allowConfirm,
      closeOnSelect: !allowConfirm
    });
  }

  async _executeDialogSelectorContract({ target, value, resolvedBehavior, trace }) {
    const surface = await this._resolveSurfaceRoot(Executor.DIALOG_SURFACE_SELECTORS, trace, 'dialog selector surface', false);
    if (this._normalizeMatchText(String(value ?? ''))) {
      await this._fillSurfaceSearchInput(surface, String(value), trace);
    }

    if (await this._surfaceHasCandidates(surface, Executor.TABLE_ROW_SELECTORS)) {
      return await this._executeSurfaceExactMatch({
        strategy: 'dialog_table_exact_match',
        root: surface,
        candidateSelectors: Executor.TABLE_ROW_SELECTORS,
        value,
        target,
        resolvedBehavior,
        trace,
        allowConfirm: true,
        closeOnSelect: false
      });
    }

    if (await this._surfaceHasCandidates(surface, Executor.TREE_NODE_SELECTORS)) {
      return await this._executeSurfaceExactMatch({
        strategy: 'dialog_tree_exact_match',
        root: surface,
        candidateSelectors: Executor.TREE_NODE_SELECTORS,
        value,
        target,
        resolvedBehavior,
        trace,
        allowConfirm: true,
        closeOnSelect: false
      });
    }

    return await this._executeSurfaceExactMatch({
      strategy: 'dialog_option_exact_match',
      root: surface,
      candidateSelectors: Executor.OPTION_SELECTORS,
      value,
      target,
      resolvedBehavior,
      trace,
      allowConfirm: true,
      closeOnSelect: false
    });
  }

  async _executeTableFilterContract({ target, value, resolvedBehavior, trace }) {
    const surface = await this._resolveSurfaceRoot(Executor.DIALOG_SURFACE_SELECTORS, trace, 'table filter dialog surface', true);
    const allowConfirm = Boolean(surface);
    const root = surface || this.page;
    if (allowConfirm && this._normalizeMatchText(String(value ?? ''))) {
      await this._fillSurfaceSearchInput(surface, String(value), trace);
    }
    return await this._executeSurfaceExactMatch({
      strategy: allowConfirm ? 'dialog_table_exact_match' : 'table_surface_exact_match',
      root,
      candidateSelectors: Executor.TABLE_ROW_SELECTORS,
      value,
      target,
      resolvedBehavior,
      trace,
      allowConfirm,
      closeOnSelect: !allowConfirm
    });
  }

  async _executeSurfaceExactMatch({ strategy, root, candidateSelectors, value, target, resolvedBehavior, trace, allowConfirm, closeOnSelect }) {
    const expected = String(value ?? '');
    const expectedNorm = this._normalizeMatchText(expected);
    if (!expectedNorm) {
      throw new ExecutorError(`${strategy} requires a non-empty exact value`);
    }

    const beforeValue = await this._readFieldCurrentValue(target.fieldid, resolvedBehavior);
    const candidates = await this._collectSurfaceCandidates(root, candidateSelectors);
    this._trace(trace, 'collect_candidates', 'collected visible selection candidates from runtime surface', {
      strategy,
      candidateCount: candidates.length,
      candidateTexts: candidates.slice(0, 20).map((candidate) => candidate.text)
    });

    const matched = candidates.filter((candidate) => candidate.normalizedText === expectedNorm);
    if (matched.length === 0) {
      throw new ExecutorError(`${strategy} found no exact match for value '${expected}'`);
    }
    if (matched.length > 1) {
      throw new ExecutorError(`${strategy} resolved to multiple exact matches for value '${expected}'`);
    }

    await matched[0].locator.click({ timeout: this.timeout });
    this._trace(trace, 'select_candidate', 'selected unique exact candidate', {
      strategy,
      text: matched[0].text
    });
    await this.page.waitForTimeout(200);

    if (allowConfirm && await this._locatorIsVisible(root)) {
      const confirmed = await this._clickConfirmButton(root, trace);
      if (!confirmed && await this._locatorIsVisible(root)) {
        throw new ExecutorError(`${strategy} requires an explicit confirm action before closing`);
      }
    }

    const afterSelect = await this._observeRuntime();
    this._trace(trace, 'observe_after_surface_selection', 'captured runtime state after surface selection', this._observationDict(afterSelect));

    const afterValue = await this._readFieldCurrentValue(target.fieldid, resolvedBehavior);
    const beforeNorm = this._normalizeMatchText(beforeValue);
    const afterNorm = this._normalizeMatchText(afterValue);
    if (expectedNorm && afterNorm.includes(expectedNorm)) {
      return { strategy, selectors: [...candidateSelectors] };
    }
    if (afterNorm && afterNorm !== beforeNorm) {
      return { strategy, selectors: [...candidateSelectors] };
    }
    if (closeOnSelect && !await this._locatorIsVisible(root)) {
      return { strategy, selectors: [...candidateSelectors] };
    }
    if (allowConfirm && !await this._locatorIsVisible(root)) {
      return { strategy, selectors: [...candidateSelectors] };
    }
    throw new ExecutorError(`${strategy} completed interaction but runtime result remained ambiguous`);
  }

  async _surfaceHasCandidates(root, selectors) {
    for (const selector of selectors) {
      const locator = root.locator(selector);
      const count = await locator.count();
      for (let index = 0; index < count; index += 1) {
        if (await this._locatorIsVisible(locator.nth(index))) {
          return true;
        }
      }
    }
    return false;
  }

  async _fillSurfaceSearchInput(root, value, trace) {
    const candidates = await this._collectVisibleLocators(root, Executor.SEARCH_INPUT_SELECTORS);
    if (candidates.length === 0) {
      this._trace(trace, 'surface_search_skipped', 'runtime surface had no unique search input', {
        searchInputCount: 0
      });
      return false;
    }
    if (candidates.length > 1) {
      throw new ExecutorError('dialog selector found multiple visible search inputs; explicit search target required');
    }

    await candidates[0].locator.fill('', { timeout: this.timeout });
    await candidates[0].locator.fill(value, { timeout: this.timeout });
    this._trace(trace, 'surface_search_input', 'filled unique search input inside runtime surface', { value });
    await this.page.waitForTimeout(200);
    return true;
  }

  async _resolveSurfaceRoot(selectors, trace, label, optional) {
    const candidates = await this._collectVisibleLocators(this.page, selectors);
    this._trace(trace, 'resolve_surface', 'resolved runtime surface root candidates', {
      label,
      selectors: [...selectors],
      candidateCount: candidates.length
    });
    if (candidates.length === 0) {
      if (optional) {
        return null;
      }
      throw new ExecutorError(`${label} was not visible at runtime`);
    }
    if (candidates.length > 1) {
      throw new ExecutorError(`${label} was ambiguous at runtime`);
    }
    return candidates[0].locator;
  }

  async _collectSurfaceCandidates(root, selectors) {
    const results = [];
    for (const item of await this._collectVisibleLocators(root, selectors)) {
      const text = await this._readLocatorText(item.locator);
      const normalizedText = this._normalizeMatchText(text);
      if (!normalizedText) {
        continue;
      }
      results.push({
        selector: item.selector,
        locator: item.locator,
        text,
        normalizedText
      });
    }
    return results;
  }

  async _collectVisibleLocators(root, selectors) {
    const visible = [];
    for (const selector of selectors) {
      const locator = root.locator(selector);
      const count = await locator.count();
      for (let index = 0; index < count; index += 1) {
        const candidate = locator.nth(index);
        if (await this._locatorIsVisible(candidate)) {
          visible.push({ selector, locator: candidate });
        }
      }
    }
    return visible;
  }

  async _clickConfirmButton(root, trace) {
    const candidates = await this._collectVisibleLocators(root, Executor.CONFIRM_BUTTON_SELECTORS);
    const matches = [];
    for (const candidate of candidates) {
      const text = await this._readLocatorText(candidate.locator);
      const normalized = this._normalizeMatchText(text);
      if (normalized === '确定' || normalized === '确认') {
        matches.push({ locator: candidate.locator, text });
      }
    }
    this._trace(trace, 'confirm_candidates', 'resolved confirm button candidates inside runtime surface', {
      candidateCount: matches.length,
      texts: matches.map((item) => item.text)
    });
    if (matches.length === 0) {
      return false;
    }
    if (matches.length > 1) {
      throw new ExecutorError('confirm button was ambiguous inside runtime surface');
    }
    await matches[0].locator.click({ timeout: this.timeout });
    this._trace(trace, 'confirm_surface', 'clicked unique confirm button inside runtime surface', {
      text: matches[0].text
    });
    await this.page.waitForTimeout(200);
    return true;
  }

  async _locatorIsVisible(locator) {
    try {
      return Boolean(await locator.isVisible({ timeout: 300 }));
    } catch (_error) {
      try {
        return Boolean(await locator.isVisible());
      } catch (_error2) {
        return false;
      }
    }
  }

  async _readLocatorText(locator) {
    try {
      const text = await locator.innerText();
      if (text) {
        return String(text).trim();
      }
    } catch (_error) {
      // noop
    }
    try {
      const text = await locator.textContent();
      if (text) {
        return String(text).trim();
      }
    } catch (_error) {
      // noop
    }
    for (const attr of ['aria-label', 'title', 'value']) {
      try {
        const text = await locator.getAttribute(attr);
        if (text) {
          return String(text).trim();
        }
      } catch (_error) {
        // noop
      }
    }
    return '';
  }

  async _readFieldCurrentValue(fieldid, behavior) {
    const selectors = this._buildFillSelectors(fieldid, behavior);
    try {
      const locator = await this._resolveProtocolTarget(selectors);
      return String(await locator.evaluate((el) => String(
        (typeof el.value !== 'undefined' && el.value) ||
        el.getAttribute('value') ||
        el.textContent ||
        ''
      ).trim()) || '').trim();
    } catch (_error) {
      return '';
    }
  }

  async _runProbe({ probeLocator, intent }) {
    if (intent === 'click') {
      await probeLocator.click({ timeout: this.timeout });
      return true;
    }

    if (intent === 'fill') {
      await probeLocator.click({ timeout: this.timeout });
      return false;
    }

    throw new ExecutorError(`Unsupported probe intent: ${intent}`);
  }

  _refineBehavior({ target, intent, candidateBehavior, before, after }) {
    if (target.semanticType === 'tab' || target.semanticType === 'step') {
      return candidateBehavior;
    }
    if (after.visibleDialogs > before.visibleDialogs) {
      if (after.visibleTreeNodes > 0) {
        return 'tree_selector';
      }
      return 'dialog_selector';
    }
    if (after.visibleMenus > before.visibleMenus) {
      return intent === 'click' ? 'dropdown_trigger' : 'search_select';
    }
    if (after.visibleListboxes > before.visibleListboxes) {
      return 'search_select';
    }
    if (after.visibleTables > before.visibleTables && intent === 'fill') {
      return 'table_filter';
    }
    return candidateBehavior;
  }

  _selectContract({ target, intent, behavior }) {
    if (intent === 'click') {
      if (target.semanticType === 'tab') {
        return 'tab_switch';
      }
      if (target.semanticType === 'step') {
        return 'step_switch';
      }
      if (behavior === 'menuitem') {
        return 'menuitem_select';
      }
      if (behavior === 'dropdown_trigger') {
        return 'open_surface';
      }
      return 'direct_action';
    }

    if (['text_input', 'textarea', 'native_select', 'date_input'].includes(behavior)) {
      return 'input';
    }
    if (behavior === 'search_select') {
      return 'searchable_select';
    }
    if (behavior === 'tree_selector') {
      return 'tree_selector';
    }
    if (behavior === 'dialog_selector') {
      return 'dialog_selector';
    }
    if (behavior === 'table_filter') {
      return 'table_filter';
    }

    throw new ExecutorError(`Unsupported behavior for fill contract: ${behavior}`);
  }

  _buildFillSelectors(fieldid, behavior) {
    if (behavior === 'native_select') {
      return [
        `select[fieldid="${fieldid}"]`,
        `[fieldid="${fieldid}"] select`
      ];
    }
    if (behavior === 'textarea') {
      return [
        `textarea[fieldid="${fieldid}"]`,
        `[fieldid="${fieldid}"] textarea`,
        `input[fieldid="${fieldid}"]`,
        `[fieldid="${fieldid}"] input`
      ];
    }
    if (behavior === 'search_select') {
      return [
        `input[fieldid="${fieldid}"]`,
        `input[fieldid="${fieldid}_search_input"]`,
        `input[fieldid="${fieldid}_input"]`,
        `[fieldid="${fieldid}"] input`
      ];
    }
    return [
      `input[fieldid="${fieldid}"]`,
      `textarea[fieldid="${fieldid}"]`,
      `[fieldid="${fieldid}"] input`,
      `[fieldid="${fieldid}"] textarea`,
      `select[fieldid="${fieldid}"]`,
      `[fieldid="${fieldid}"] select`
    ];
  }

  _primaryProbeSelector(target, intent) {
    const fieldid = target.fieldid;
    if (intent === 'fill') {
      return this._buildFillSelectors(fieldid, target.behaviorType || 'text_input')[0];
    }
    return `[fieldid="${fieldid}"]`;
  }

  _defaultBehaviorFor(target, intent) {
    if (intent === 'fill') {
      return 'text_input';
    }
    if (target.semanticType === 'tab') {
      return 'tab';
    }
    if (target.semanticType === 'step') {
      return 'step';
    }
    return 'button';
  }

  async _resolveProtocolTarget(selectors) {
    if (!selectors || selectors.length === 0) {
      throw new ExecutorError('No selectors were provided to resolve semantic target');
    }

    for (const selector of selectors) {
      const locator = this.page.locator(selector);
      const visibleCandidates = [];
      const count = await locator.count();
      for (let index = 0; index < count; index += 1) {
        const candidate = locator.nth(index);
        if (await this._locatorIsVisible(candidate)) {
          visibleCandidates.push(candidate);
        }
      }

      if (visibleCandidates.length === 1) {
        return visibleCandidates[0];
      }
      if (visibleCandidates.length > 1) {
        throw new ExecutorError(`Semantic selector resolved to multiple visible elements: ${selector}`, {
          selector,
          count: visibleCandidates.length
        });
      }
    }

    throw new ExecutorError(`No visible element matched semantic selectors: ${selectors.join(', ')}`);
  }

  async _observeRuntime() {
    if (typeof this.page.evaluate !== 'function') {
      return {
        url: '',
        visibleDialogs: 0,
        visibleMenus: 0,
        visibleListboxes: 0,
        visibleOverlays: 0,
        visibleTables: 0,
        visibleTreeNodes: 0,
        visibleInputs: 0,
        activeFieldid: '',
        activeRole: '',
        domSignature: '',
        networkEntries: 0
      };
    }

    const result = await this.page.evaluate(() => {
      const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
      const countVisible = (selector) =>
        Array.from(document.querySelectorAll(selector)).filter(visible).length;
      const active = document.activeElement;
      const bodyText = ((document.body && (document.body.innerText || document.body.textContent)) || '')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 400);
      return {
        url: location.href,
        visibleDialogs: countVisible('.yy-modal-holder, #generalTransfer, .wui-modal, .ant-modal, [role="dialog"]'),
        visibleMenus: countVisible('.wui-dropdown-menu, .ant-dropdown-menu, [role="menu"]'),
        visibleListboxes: countVisible('[role="listbox"], .wui-select-dropdown:not(.wui-select-dropdown-hidden)'),
        visibleOverlays: countVisible('.wui-spin-backdrop, .ant-spin-blur, .wui-loading, .ant-modal-mask'),
        visibleTables: countVisible('.wui-table, table, .ant-table'),
        visibleTreeNodes: countVisible('.wui-select-tree-treenode, .ant-tree-treenode, [role="treeitem"]'),
        visibleInputs: countVisible('input, textarea, select'),
        activeFieldid: active && active.getAttribute ? String(active.getAttribute('fieldid') || '') : '',
        activeRole: active && active.getAttribute ? String(active.getAttribute('role') || '') : '',
        domSignature: bodyText
      };
    });

    let networkEntries = 0;
    if (this.networkObserver) {
      try {
        networkEntries = Number(this.networkObserver() || 0);
      } catch (_error) {
        networkEntries = 0;
      }
    }

    return {
      ...result,
      networkEntries
    };
  }

  _observationDict(observation) {
    return {
      url: observation.url,
      visibleDialogs: observation.visibleDialogs,
      visibleMenus: observation.visibleMenus,
      visibleListboxes: observation.visibleListboxes,
      visibleOverlays: observation.visibleOverlays,
      visibleTables: observation.visibleTables,
      visibleTreeNodes: observation.visibleTreeNodes,
      visibleInputs: observation.visibleInputs,
      activeFieldid: observation.activeFieldid,
      activeRole: observation.activeRole,
      networkEntries: observation.networkEntries
    };
  }

  _normalizeMatchText(value) {
    return String(value || '').replace(/[\s:：*]+/g, '').trim();
  }

  _trace(trace, phase, message, data = {}) {
    trace.push({ phase, message, data });
  }
}

module.exports = {
  Executor,
  ExecutorError
};
