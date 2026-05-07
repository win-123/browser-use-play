class MappingError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = 'MappingError';
    this.details = details;
  }
}

class MappingConflictError extends MappingError {
  constructor(message, details = {}) {
    super(message, details);
    this.name = 'MappingConflictError';
  }
}

class MappingNotFoundError extends MappingError {
  constructor(message, details = {}) {
    super(message, details);
    this.name = 'MappingNotFoundError';
  }
}

function normalizeWhitespace(value) {
  return String(value || '')
    .replace(/[\s\n\r\t]+/g, ' ')
    .trim();
}

function normalizeLookupText(value) {
  return normalizeWhitespace(value).replace(/[：:*]/g, '').replace(/\s+/g, '');
}

function normalizeFieldKey(value) {
  let normalized = String(value || '').trim();
  for (const suffix of ['_search_input', '_input_search', '_input', '_btn', '_search']) {
    if (normalized.endsWith(suffix)) {
      normalized = normalized.slice(0, -suffix.length);
    }
  }
  normalized = normalized.replace(/^[a-z]+_form_\d+_/, '');
  return normalized;
}

function camelCase(parts) {
  const [first, ...rest] = parts.filter(Boolean);
  if (!first) {
    return '';
  }
  return first + rest.map((item) => item[0].toUpperCase() + item.slice(1)).join('');
}

function dedupe(items) {
  return [...new Set(items.filter(Boolean))];
}

function walkNodes(node, predicate, results = []) {
  if (Array.isArray(node)) {
    for (const item of node) {
      walkNodes(item, predicate, results);
    }
    return results;
  }

  if (!node || typeof node !== 'object') {
    return results;
  }

  if (predicate(node)) {
    results.push(node);
  }

  for (const value of Object.values(node)) {
    if (Array.isArray(value) || (value && typeof value === 'object')) {
      walkNodes(value, predicate, results);
    }
  }

  return results;
}

function collectNodesWithAncestors(node, predicate, ancestors = [], results = []) {
  if (Array.isArray(node)) {
    for (const item of node) {
      collectNodesWithAncestors(item, predicate, ancestors, results);
    }
    return results;
  }

  if (!node || typeof node !== 'object') {
    return results;
  }

  if (predicate(node, ancestors)) {
    results.push([node, [...ancestors]]);
  }

  const nextAncestors = [...ancestors, node];
  for (const value of Object.values(node)) {
    if (Array.isArray(value) || (value && typeof value === 'object')) {
      collectNodesWithAncestors(value, predicate, nextAncestors, results);
    }
  }

  return results;
}

function extractUidataRoot(payload) {
  const uidata = payload?.data?.uidata ?? payload?.uidata;
  if (!Array.isArray(uidata) || uidata.length === 0) {
    return null;
  }
  return uidata[0];
}

function extractFormItems(payload) {
  const root = extractUidataRoot(payload);
  if (!root) {
    return [];
  }

  return walkNodes(root, (node) => node?.nodeType === 'formItem').map((item) => ({
    stableKey: normalizeFieldKey(item.dataField || item.name || ''),
    rawDataField: String(item.dataField || ''),
    templateName: String(item.name || ''),
    label: String(item.label || '')
  })).filter((item) => item.stableKey && item.label);
}

function extractLeafActions(payload) {
  const root = extractUidataRoot(payload);
  if (!root) {
    return [];
  }

  return collectNodesWithAncestors(root, (node) => node?.nodeType === 'leafItem')
    .map(([item, ancestors]) => ({
      stableKey: String(item.divCode || item.name || item.label || '').trim(),
      label: String(item.label || ''),
      name: String(item.name || ''),
      divCode: String(item.divCode || ''),
      visible: Number(Number(item.hide || 0) === 1 ? 0 : 1),
      enabled: 1,
      sourceType: 'leafItem',
      actionRole: inferLeafActionRole(ancestors)
    }))
    .filter((item) => item.stableKey && item.label);
}

function inferLeafActionRole(ancestors) {
  for (let index = ancestors.length - 1; index >= 0; index -= 1) {
    const ancestor = ancestors[index];
    if (String(ancestor?.nodeType || '') !== 'toolbar') {
      continue;
    }
    const toolbarLabel = String(ancestor?.label || '');
    if (toolbarLabel.includes('表格工具条')) {
      return 'table_toolbar';
    }
    return 'footer';
  }
  return 'generic';
}

function belongsToTabs(item, ancestors) {
  if (String(item?.nodeType || '') === 'tabs') {
    return false;
  }
  return ancestors.some((ancestor) => {
    const nodeType = String(ancestor?.nodeType || '');
    const name = String(ancestor?.name || '');
    return nodeType === 'tabs' || name === 'LCDTabs' || name === 'LCDBITabs';
  });
}

function extractTabItems(payload) {
  const root = extractUidataRoot(payload);
  if (!root) {
    return [];
  }

  return collectNodesWithAncestors(
    root,
    (node, ancestors) => String(node?.label || '').trim() && belongsToTabs(node, ancestors)
  )
    .map(([item, ancestors]) => {
      const directParent = ancestors[ancestors.length - 1] || {};
      const directType = String(directParent?.nodeType || '');
      const directName = String(directParent?.name || '');
      if (directType !== 'tabs' && directName !== 'LCDTabs' && directName !== 'LCDBITabs') {
        return null;
      }
      return {
        stableKey: String(item.divCode || item.label || '').trim(),
        label: String(item.label || '').trim(),
        divCode: String(item.divCode || '').trim()
      };
    })
    .filter((item) => item && item.stableKey && item.label);
}

function isStepNode(node) {
  const label = String(node?.label || node?.title || '').trim();
  if (!label) {
    return false;
  }
  if (String(node?.name || '') === 'YDFStepsNext') {
    return false;
  }
  return Boolean(extractStepValue(node) || extractStepCode(node) || node?.divCode || node?.key);
}

function extractStepValue(node) {
  return String(node?.stepValue || node?.stepvalue || node?.value || node?.cCode || '').trim();
}

function extractStepCode(node) {
  return String(node?.stepcode || node?.stepCode || node?.code || '').trim();
}

function extractStepItems(payload) {
  const root = extractUidataRoot(payload);
  if (!root) {
    return [];
  }

  const seen = new Set();
  return collectNodesWithAncestors(root, (node) => isStepNode(node))
    .map(([item]) => {
      const label = String(item.label || item.title || '').trim();
      const stepValue = extractStepValue(item);
      const stepCode = extractStepCode(item);
      const divCode = String(item.divCode || item.key || '').trim();
      const stableKey = String(stepValue || stepCode || divCode || label).trim();
      const uniqueKey = `${normalizeLookupText(label)}::${normalizeLookupText(stepValue || stepCode || divCode)}`;
      if (!stableKey || !label || seen.has(uniqueKey)) {
        return null;
      }
      seen.add(uniqueKey);
      return {
        stableKey,
        label,
        stepValue,
        stepCode,
        divCode
      };
    })
    .filter((item) => item && item.stableKey && item.label);
}

function extractBtnSource(payload) {
  const results = [];
  const stack = [payload];

  while (stack.length > 0) {
    const current = stack.pop();
    if (Array.isArray(current)) {
      for (const item of current) {
        stack.push(item);
      }
      continue;
    }

    if (!current || typeof current !== 'object') {
      continue;
    }

    for (const [key, value] of Object.entries(current)) {
      if (key.toLowerCase() === 'btnsource' && Array.isArray(value)) {
        for (const item of value) {
          results.push({
            stableKey: String(item.divCode || item.name || item.label || '').trim(),
            label: String(item.label || item.name || ''),
            name: String(item.name || ''),
            divCode: String(item.divCode || ''),
            visible: Number(item.bVisible ?? item.visible ?? 0),
            enabled: Number(item.bEnable ?? item.enabled ?? 0),
            sourceType: 'btnSource'
          });
        }
      } else if (value && (Array.isArray(value) || typeof value === 'object')) {
        stack.push(value);
      }
    }
  }

  return results.filter((item) => item.stableKey && item.label);
}

function buildActionSchemaFromBtnSource(item, variantCode = '') {
  return {
    stableKey: String(item.divCode || item.name || item.label || '').trim(),
    label: String(item.label || item.name || ''),
    name: String(item.name || ''),
    divCode: String(item.divCode || ''),
    visible: Number(item.bVisible ?? item.visible ?? 0),
    enabled: Number(item.bEnable ?? item.enabled ?? 0),
    sourceType: 'btnSource',
    actionRole: 'generic',
    variantCode
  };
}

function normalizeConditionTokens(value) {
  if (value == null) {
    return [];
  }
  if (typeof value === 'string') {
    return splitConditionValues(value).filter(Boolean);
  }
  if (Array.isArray(value)) {
    return value.flatMap((item) => normalizeConditionTokens(item));
  }
  return [];
}

function splitConditionValues(value) {
  const text = String(value || '').trim().replace(/^[[(]|[\])]$/g, '');
  if (!text) {
    return [];
  }
  return text
    .split(/[,|]/)
    .map((part) => part.trim().replace(/^['"]|['"]$/g, ''))
    .filter(Boolean);
}

function formulaOperandToText(value) {
  if (typeof value === 'string') {
    return value.trim();
  }
  if (value && typeof value === 'object') {
    for (const key of ['code', 'label', 'value', 'text', 'key']) {
      const raw = value[key];
      if (typeof raw === 'string' && raw.trim()) {
        return raw.trim();
      }
    }
  }
  return '';
}

function stringifyCondition(condition) {
  if (condition == null) {
    return '';
  }
  if (typeof condition === 'string') {
    return condition.trim();
  }
  if (Array.isArray(condition)) {
    return condition.map((item) => stringifyCondition(item)).filter(Boolean).join(' and ');
  }
  if (typeof condition === 'object') {
    if (typeof condition.text === 'string') {
      return condition.text.trim();
    }
    if (Array.isArray(condition.items)) {
      const parts = [];
      for (const item of condition.items) {
        const left = formulaOperandToText(item.l);
        const op = formulaOperandToText(item.op);
        const right = formulaOperandToText(item.r);
        if (left || op || right) {
          parts.push(`${left} ${op} ${right}`.trim());
        }
      }
      return parts.join(' and ');
    }
  }
  return String(condition);
}

function extractStepValuesFromCondition(condition) {
  const results = [];
  if (condition && typeof condition === 'object' && !Array.isArray(condition)) {
    if (Array.isArray(condition.items)) {
      for (const item of condition.items) {
        const left = formulaOperandToText(item.l).toLowerCase();
        const right = formulaOperandToText(item.r);
        if (left.includes('step')) {
          results.push(...splitConditionValues(right));
        }
      }
    } else {
      for (const value of Object.values(condition)) {
        results.push(...extractStepValuesFromCondition(value));
      }
    }
  } else if (Array.isArray(condition)) {
    for (const item of condition) {
      results.push(...extractStepValuesFromCondition(item));
    }
  } else if (typeof condition === 'string') {
    const regex = /(stepvalue|stepcode|stepto)\s*(?:==|=|===|in|包含)\s*['"]?([A-Za-z0-9_,|-]+)/ig;
    let match;
    while ((match = regex.exec(condition))) {
      results.push(...splitConditionValues(match[2]));
    }
  }
  return dedupe(results);
}

function extractRowConditions(condition) {
  const results = [];
  if (condition && typeof condition === 'object' && !Array.isArray(condition)) {
    if (Array.isArray(condition.items)) {
      for (const item of condition.items) {
        const fieldKey = formulaOperandToText(item.l);
        if (!fieldKey || fieldKey.toLowerCase().includes('step')) {
          continue;
        }
        const operator = formulaOperandToText(item.op) || '==';
        const value = formulaOperandToText(item.r);
        if (!value) {
          continue;
        }
        results.push({ fieldKey, operator, value });
      }
    } else {
      for (const value of Object.values(condition)) {
        results.push(...extractRowConditions(value));
      }
    }
  } else if (Array.isArray(condition)) {
    for (const item of condition) {
      results.push(...extractRowConditions(item));
    }
  } else if (typeof condition === 'string') {
    const regex = /([A-Za-z_][A-Za-z0-9_.]+)\s*(==|=|===|!=|<>|in|包含)\s*['"]?([A-Za-z0-9_,|-]+)/g;
    let match;
    while ((match = regex.exec(condition))) {
      const [, fieldKey, operator, value] = match;
      if (fieldKey.toLowerCase().includes('step')) {
        continue;
      }
      results.push({ fieldKey, operator, value });
    }
  }
  return results;
}

function extractActionVariants(payload) {
  const results = [];
  const stack = [payload];

  while (stack.length > 0) {
    const current = stack.pop();
    if (Array.isArray(current)) {
      stack.push(...current);
      continue;
    }
    if (!current || typeof current !== 'object') {
      continue;
    }

    for (const [key, value] of Object.entries(current)) {
      if (String(key).toLowerCase() === 'statustobtn' && Array.isArray(value)) {
        for (const item of value) {
          if (!item || typeof item !== 'object') {
            continue;
          }
          const variantCode = String(item.cCode || item.code || item.key || item.stepValue || '').trim();
          const condition = item.cCondition;
          const stepValues = dedupe([
            ...extractStepValuesFromCondition(condition),
            ...normalizeConditionTokens(item.stepValue),
            ...normalizeConditionTokens(item.stepValues),
            ...normalizeConditionTokens(item.stepcode),
            ...normalizeConditionTokens(item.stepCode),
            variantCode
          ]);
          const actions = (item.btnSource || [])
            .filter((action) => action && typeof action === 'object')
            .map((action) => buildActionSchemaFromBtnSource(action, variantCode))
            .filter((action) => action.stableKey && action.label);
          if (!variantCode || actions.length === 0) {
            continue;
          }
          results.push({
            variantCode,
            conditionText: stringifyCondition(condition),
            stepValues,
            rowConditions: extractRowConditions(condition),
            actions
          });
        }
      } else if (value && (Array.isArray(value) || typeof value === 'object')) {
        stack.push(value);
      }
    }
  }

  return results;
}

async function collectDomSnapshot(page) {
  return await page.evaluate(() => {
    const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
    const normalizeText = (text) => (text || '').replace(/[\s\n\r\t]+/g, ' ').trim();
    const normalizeLabel = (text) => normalizeText(text).replace(/[：:*]/g, '').trim();

    const fieldItems = [];
    const seenFields = new Set();
    const fieldNodes = Array.from(document.querySelectorAll('input[fieldid], textarea[fieldid], select[fieldid], [fieldid] input, [fieldid] textarea, [fieldid] select'));

    for (const node of fieldNodes) {
      if (!visible(node)) {
        continue;
      }

      const directFieldId = node.getAttribute('fieldid');
      const host = node.closest('[fieldid]');
      const fieldid = directFieldId || (host ? host.getAttribute('fieldid') : '');
      if (!fieldid || seenFields.has(fieldid)) {
        continue;
      }
      seenFields.add(fieldid);

      const container =
        node.closest('.form-item, .wui-form-item, [class*="formItem"], [class*="form-item"], td, th') ||
        host ||
        node.parentElement;

      let labelText = '';
      const containerFieldIds = [];
      if (container) {
        const relatedNodes = [container, ...container.querySelectorAll('[fieldid]')];
        for (const relatedNode of relatedNodes) {
          const relatedFieldId = relatedNode.getAttribute && relatedNode.getAttribute('fieldid');
          if (relatedFieldId) {
            containerFieldIds.push(relatedFieldId);
          }
        }
        const labels = Array.from(container.querySelectorAll('label, span, div, td, th'));
        for (const labelNode of labels) {
          if (!visible(labelNode)) {
            continue;
          }
          const text = normalizeLabel(labelNode.textContent);
          if (!text || text.length > 40) {
            continue;
          }
          if (labelNode.querySelector('input, textarea, select, button, [role="button"]')) {
            continue;
          }
          if (text === fieldid) {
            continue;
          }
          labelText = text;
          break;
        }
      }

      fieldItems.push({
        fieldid,
        labelText,
        tagName: String(node.tagName || '').toLowerCase(),
        inputType: String(node.getAttribute('type') || '').toLowerCase(),
        role: String(node.getAttribute('role') || '').toLowerCase(),
        className: String(node.className || ''),
        hostTagName: String((host && host.tagName) || '').toLowerCase(),
        containerFieldIds: Array.from(new Set(containerFieldIds))
      });
    }

    const actionItems = [];
    const seenActions = new Set();
    const actionNodes = Array.from(document.querySelectorAll('[fieldid]'));

    for (const node of actionNodes) {
      if (!visible(node)) {
        continue;
      }

      const fieldid = node.getAttribute('fieldid');
      if (!fieldid || seenActions.has(fieldid)) {
        continue;
      }

      const className = String(node.className || '');
      const tagName = String(node.tagName || '').toLowerCase();
      const isButtonLike =
        tagName === 'button' ||
        node.getAttribute('role') === 'button' ||
        /button|btn/i.test(className) ||
        /btn/i.test(fieldid);

      if (!isButtonLike) {
        continue;
      }

      seenActions.add(fieldid);
      actionItems.push({
        fieldid,
        text: normalizeText(node.innerText || node.textContent || ''),
        tagName,
        role: String(node.getAttribute('role') || '').toLowerCase(),
        className
      });
    }

    const tabItems = [];
    const seenTabs = new Set();
    const tabNodes = Array.from(document.querySelectorAll('[role="tab"], [role="tab"] [fieldid], [fieldid$="_tab"]'));
    for (const rawNode of tabNodes) {
      const node = rawNode.closest('[role="tab"]') || rawNode;
      if (!visible(node)) {
        continue;
      }

      const fieldNode =
        (node.hasAttribute('fieldid') ? node : node.querySelector('[fieldid]')) ||
        (String(rawNode.getAttribute && rawNode.getAttribute('fieldid') || '').endsWith('_tab') ? rawNode : null);
      const fieldid = fieldNode && fieldNode.getAttribute ? fieldNode.getAttribute('fieldid') : '';
      if (!fieldid || seenTabs.has(fieldid)) {
        continue;
      }
      seenTabs.add(fieldid);

      tabItems.push({
        fieldid,
        text: normalizeText(node.innerText || node.textContent || fieldNode.innerText || fieldNode.textContent || ''),
        nodeKey: String(node.getAttribute('nodekey') || fieldNode.getAttribute('nodekey') || ''),
        active:
          String(node.getAttribute('aria-selected') || '').toLowerCase() === 'true' ||
          /active/i.test(String(node.className || ''))
      });
    }

    const stepItems = [];
    const seenSteps = new Set();
    const stepNodes = Array.from(document.querySelectorAll(
      '.wui-steps-item, .ant-steps-item, [aria-current="step"], [class*="steps"] [fieldid], [class*="step"] [fieldid]'
    ));
    for (const rawNode of stepNodes) {
      const node =
        rawNode.closest('.wui-steps-item, .ant-steps-item, [aria-current="step"], [role="listitem"]') ||
        rawNode;
      if (!visible(node)) {
        continue;
      }

      const fieldNode =
        (node.hasAttribute('fieldid') ? node : node.querySelector('[fieldid]')) ||
        (rawNode.hasAttribute('fieldid') ? rawNode : null);
      const fieldid = fieldNode && fieldNode.getAttribute ? fieldNode.getAttribute('fieldid') : '';
      if (!fieldid || seenSteps.has(fieldid)) {
        continue;
      }
      seenSteps.add(fieldid);

      stepItems.push({
        fieldid,
        text: normalizeText(node.innerText || node.textContent || fieldNode.innerText || fieldNode.textContent || ''),
        nodeKey: String(node.getAttribute('nodekey') || fieldNode.getAttribute('nodekey') || ''),
        active:
          String(node.getAttribute('aria-current') || '').toLowerCase() === 'step' ||
          /active|process|current/i.test(String(node.className || ''))
      });
    }

    return {
      fields: fieldItems,
      actions: actionItems,
      tabs: tabItems,
      steps: stepItems
    };
  });
}

function scoreFieldCandidate(fieldItem, candidate) {
  let score = 0;
  const labelA = normalizeLookupText(fieldItem.label);
  const labelB = normalizeLookupText(candidate.labelText);
  const fieldidKey = normalizeFieldKey(candidate.fieldid);

  if (labelA && labelA === labelB) {
    score += 100;
  }
  if (fieldItem.stableKey && fieldidKey === fieldItem.stableKey) {
    score += 80;
  }
  if (fieldItem.templateName && fieldidKey === normalizeFieldKey(fieldItem.templateName)) {
    score += 60;
  }
  if (fieldItem.rawDataField && fieldidKey === normalizeFieldKey(fieldItem.rawDataField)) {
    score += 60;
  }

  return score;
}

function scoreActionCandidate(actionItem, candidate) {
  let score = 0;
  const labelA = normalizeLookupText(actionItem.label);
  const labelB = normalizeLookupText(candidate.text);
  const fieldidKey = normalizeFieldKey(candidate.fieldid);

  if (labelA && labelA === labelB) {
    score += 100;
  }
  if (actionItem.divCode && fieldidKey === normalizeFieldKey(actionItem.divCode)) {
    score += 80;
  }
  if (actionItem.name && fieldidKey === normalizeFieldKey(actionItem.name)) {
    score += 60;
  }

  return score;
}

function scoreTabCandidate(tabItem, candidate) {
  let score = 0;
  const labelA = normalizeLookupText(tabItem.label);
  const labelB = normalizeLookupText(candidate.text);
  const fieldidKey = normalizeFieldKey(candidate.fieldid);
  const nodeKey = normalizeFieldKey(candidate.nodeKey);

  if (labelA && labelA === labelB) {
    score += 100;
  }
  if (tabItem.divCode && fieldidKey === normalizeFieldKey(tabItem.divCode)) {
    score += 80;
  }
  if (tabItem.divCode && nodeKey === normalizeFieldKey(tabItem.divCode)) {
    score += 60;
  }
  return score;
}

function scoreStepCandidate(stepItem, candidate) {
  let score = 0;
  const labelA = normalizeLookupText(stepItem.label);
  const labelB = normalizeLookupText(candidate.text);
  const fieldidKey = normalizeFieldKey(candidate.fieldid);
  const nodeKey = normalizeFieldKey(candidate.nodeKey);

  if (labelA && labelA === labelB) {
    score += 100;
  }
  for (const value of [stepItem.stepValue, stepItem.stepCode, stepItem.divCode, stepItem.stableKey]) {
    const normalized = normalizeFieldKey(value);
    if (!normalized) {
      continue;
    }
    if (fieldidKey === normalized) {
      score += 80;
    }
    if (nodeKey === normalized) {
      score += 60;
    }
  }
  return score;
}

function resolveUniqueField(fieldItem, candidates) {
  const scored = candidates
    .map((candidate) => ({
      ...candidate,
      score: scoreFieldCandidate(fieldItem, candidate)
    }))
    .filter((candidate) => candidate.score > 0)
    .sort((left, right) => right.score - left.score);

  if (scored.length === 0) {
    throw new MappingNotFoundError(`Field mapping not found: ${fieldItem.label}`, {
      field: fieldItem
    });
  }

  const bestScore = scored[0].score;
  const bestMatches = scored.filter((candidate) => candidate.score === bestScore);
  const uniqueFieldIds = dedupe(bestMatches.map((candidate) => candidate.fieldid));

  if (uniqueFieldIds.length !== 1) {
    throw new MappingConflictError(`Field mapping is not unique: ${fieldItem.label}`, {
      field: fieldItem,
      candidates: bestMatches
    });
  }

  return bestMatches[0];
}

function resolveUniqueAction(actionItem, candidates) {
  const scored = candidates
    .map((candidate) => ({
      ...candidate,
      score: scoreActionCandidate(actionItem, candidate)
    }))
    .filter((candidate) => candidate.score > 0)
    .sort((left, right) => right.score - left.score);

  if (scored.length === 0) {
    throw new MappingNotFoundError(`Action mapping not found: ${actionItem.label}`, {
      action: actionItem
    });
  }

  const bestScore = scored[0].score;
  const bestMatches = scored.filter((candidate) => candidate.score === bestScore);
  const uniqueFieldIds = dedupe(bestMatches.map((candidate) => candidate.fieldid));

  if (uniqueFieldIds.length !== 1) {
    throw new MappingConflictError(`Action mapping is not unique: ${actionItem.label}`, {
      action: actionItem,
      candidates: bestMatches
    });
  }

  return bestMatches[0];
}

function resolveUniqueTab(tabItem, candidates) {
  const scored = candidates
    .map((candidate) => ({
      ...candidate,
      score: scoreTabCandidate(tabItem, candidate)
    }))
    .filter((candidate) => candidate.score > 0)
    .sort((left, right) => right.score - left.score);

  if (scored.length === 0) {
    throw new MappingNotFoundError(`Tab mapping not found: ${tabItem.label}`, {
      tab: tabItem
    });
  }

  const bestScore = scored[0].score;
  const bestMatches = scored.filter((candidate) => candidate.score === bestScore);
  const uniqueFieldIds = dedupe(bestMatches.map((candidate) => candidate.fieldid));

  if (uniqueFieldIds.length !== 1) {
    throw new MappingConflictError(`Tab mapping is not unique: ${tabItem.label}`, {
      tab: tabItem,
      candidates: bestMatches
    });
  }
  return bestMatches[0];
}

function resolveUniqueStep(stepItem, candidates) {
  const scored = candidates
    .map((candidate) => ({
      ...candidate,
      score: scoreStepCandidate(stepItem, candidate)
    }))
    .filter((candidate) => candidate.score > 0)
    .sort((left, right) => right.score - left.score);

  if (scored.length === 0) {
    throw new MappingNotFoundError(`Step mapping not found: ${stepItem.label}`, {
      step: stepItem
    });
  }

  const bestScore = scored[0].score;
  const bestMatches = scored.filter((candidate) => candidate.score === bestScore);
  const uniqueFieldIds = dedupe(bestMatches.map((candidate) => candidate.fieldid));

  if (uniqueFieldIds.length !== 1) {
    throw new MappingConflictError(`Step mapping is not unique: ${stepItem.label}`, {
      step: stepItem,
      candidates: bestMatches
    });
  }
  return bestMatches[0];
}

const ACTION_LEXICON = new Map([
  ['保存并新增', ['save', 'and', 'add']],
  ['保存并继续', ['save', 'and', 'continue']],
  ['预览签章', ['preview', 'sign']],
  ['提交', ['submit']],
  ['撤回', ['withdraw']],
  ['撤销', ['revoke']],
  ['撤销签章', ['revoke', 'sign']],
  ['签章', ['sign']],
  ['保存', ['save']],
  ['新增', ['create']],
  ['查询', ['query']],
  ['审核', ['approve']],
  ['确认', ['confirm']],
  ['删除', ['remove']],
  ['关闭', ['close']]
]);

class RuntimeMapping {
  constructor({ fields, actions, tabs = [], steps = [], actionVariants = [] }) {
    this.fields = fields;
    this.actions = actions;
    this.tabs = tabs;
    this.steps = steps;
    this.actionVariants = actionVariants;
  }

  getField(name) {
    const normalized = normalizeLookupText(name);
    const matches = this.fields.filter(
      (field) =>
        normalizeLookupText(field.label) === normalized ||
        normalizeFieldKey(field.stableKey) === normalizeFieldKey(name)
    );

    if (matches.length === 0) {
      throw new MappingNotFoundError(`Field not found in mapping: ${name}`);
    }
    if (matches.length > 1) {
      throw new MappingConflictError(`Field name is ambiguous: ${name}`, { matches });
    }
    return matches[0];
  }

  describeField(name) {
    const field = this.getField(name);
    return {
      semanticType: 'field',
      stableKey: field.stableKey,
      label: field.label,
      fieldid: field.fieldid,
      behaviorType: field.behaviorType || 'text_input',
      reasoning: field.reasoning || []
    };
  }

  getActionByLabel(label) {
    const matches = this.actions.filter((action) => actionAliasMatches(action, label));

    if (matches.length === 0) {
      throw new MappingNotFoundError(`Action not found in mapping: ${label}`);
    }
    if (dedupe(matches.map((action) => action.fieldid)).length > 1) {
      throw new MappingConflictError(`Action label is ambiguous: ${label}`, { matches });
    }
    return matches[0];
  }

  describeAction(label, options = {}) {
    const action = this.resolveAction(label, options);
    return {
      semanticType: 'action',
      stableKey: action.stableKey,
      label: action.label,
      fieldid: action.fieldid,
      behaviorType: action.behaviorType || 'button',
      actionRole: action.actionRole || 'generic',
      confidence: action.confidence || 0,
      reasoning: action.reasoning || []
    };
  }

  getFooterAction(label) {
    const normalized = normalizeLookupText(label);
    let matches = this.actions.filter(
      (action) => action.actionRole === 'footer' && normalizeLookupText(action.label) === normalized
    );
    if (matches.length === 0) {
      matches = this.actions.filter(
        (action) => normalizeLookupText(action.label) === normalized
      );
    }
    if (matches.length === 0) {
      throw new MappingNotFoundError(`Footer action not found in mapping: ${label}`);
    }
    if (matches.length > 1) {
      throw new MappingConflictError(`Footer action is ambiguous: ${label}`, { matches });
    }
    return matches[0];
  }

  getTab(label) {
    const normalized = normalizeLookupText(label);
    const matches = this.tabs.filter(
      (tab) =>
        normalizeLookupText(tab.label) === normalized ||
        normalizeFieldKey(tab.stableKey) === normalizeFieldKey(label) ||
        normalizeFieldKey(tab.divCode) === normalizeFieldKey(label)
    );
    if (matches.length === 0) {
      throw new MappingNotFoundError(`Tab not found in mapping: ${label}`);
    }
    if (matches.length > 1) {
      throw new MappingConflictError(`Tab is ambiguous: ${label}`, { matches });
    }
    return matches[0];
  }

  describeTab(label) {
    const tab = this.getTab(label);
    return {
      semanticType: 'tab',
      stableKey: tab.stableKey,
      label: tab.label,
      fieldid: tab.fieldid,
      behaviorType: tab.behaviorType || 'tab',
      confidence: tab.confidence || 0,
      reasoning: tab.reasoning || []
    };
  }

  getStep(label) {
    const normalized = normalizeLookupText(label);
    const matches = this.steps.filter(
      (step) =>
        normalizeLookupText(step.label) === normalized ||
        normalizeFieldKey(step.stableKey) === normalizeFieldKey(label) ||
        normalizeFieldKey(step.stepValue) === normalizeFieldKey(label) ||
        normalizeFieldKey(step.stepCode) === normalizeFieldKey(label) ||
        normalizeFieldKey(step.divCode) === normalizeFieldKey(label)
    );
    if (matches.length === 0) {
      throw new MappingNotFoundError(`Step not found in mapping: ${label}`);
    }
    if (matches.length > 1) {
      throw new MappingConflictError(`Step is ambiguous: ${label}`, { matches });
    }
    return matches[0];
  }

  describeStep(label) {
    const step = this.getStep(label);
    return {
      semanticType: 'step',
      stableKey: step.stableKey,
      label: step.label,
      fieldid: step.fieldid,
      behaviorType: step.behaviorType || 'step',
      confidence: step.confidence || 0,
      reasoning: step.reasoning || []
    };
  }

  listTabs() {
    return [...this.tabs];
  }

  listSteps() {
    return [...this.steps];
  }

  getCurrentStep() {
    return this.steps.find((step) => step.active) || null;
  }

  listActionsForStep(stepAlias = null, { rowContext = null } = {}) {
    const stepItem = stepAlias ? this.getStep(stepAlias) : this.getCurrentStep();
    if (!stepItem || this.actionVariants.length === 0) {
      return [...this.actions];
    }

    const variantActions = [];
    const seenFieldids = new Set();
    for (const variant of this.actionVariants) {
      if (!actionVariantMatchesStep(variant, stepItem)) {
        continue;
      }
      if (!matchesRowContext(variant, rowContext)) {
        continue;
      }
      for (const action of variant.actions) {
        if (seenFieldids.has(action.fieldid)) {
          continue;
        }
        seenFieldids.add(action.fieldid);
        variantActions.push(action);
      }
    }

    if (variantActions.length > 0) {
      return variantActions;
    }
    return [...this.actions];
  }

  resolveAction(label, { stepAlias = null, rowContext = null } = {}) {
    const candidates = this.listActionsForStep(stepAlias, { rowContext })
      .filter((action) => actionAliasMatches(action, label));

    if (candidates.length === 0) {
      return this.getActionByLabel(label);
    }

    if (dedupe(candidates.map((action) => action.fieldid)).length > 1) {
      throw new MappingConflictError(`Action is ambiguous in current step context: ${label}`, {
        candidates,
        stepAlias,
        rowContext
      });
    }

    return candidates[0];
  }

  listFooterActions() {
    return this.actions.filter(
      (action) => action.visible === 1 && action.enabled === 1 && action.actionRole === 'footer'
    );
  }

  listVisibleEnabledActions() {
    const currentStep = this.getCurrentStep();
    const candidates = currentStep && this.actionVariants.length > 0
      ? this.listActionsForStep(currentStep.label)
      : this.actions;
    return candidates.filter(
      (action) => action.visible === 1 && action.enabled === 1 && action.sourceType === 'btnSource'
    );
  }
}

function translateActionLabelToMethodName(label) {
  const direct = ACTION_LEXICON.get(String(label || '').trim());
  if (direct) {
    return camelCase(direct);
  }

  const ascii = String(label || '')
    .replace(/[^a-zA-Z0-9 ]+/g, ' ')
    .split(/\s+/)
    .filter(Boolean)
    .map((part) => part.toLowerCase());

  if (ascii.length > 0) {
    return camelCase(ascii);
  }

  throw new MappingError(`Cannot translate action label into method name: ${label}`, {
    label
  });
}

function buildMapping({ schemaEntries, domSnapshot }) {
  if (!Array.isArray(schemaEntries) || schemaEntries.length === 0) {
    throw new MappingNotFoundError('No schema entries were captured');
  }

  const fieldMap = new Map();
  const actionMap = new Map();
  const tabMap = new Map();
  const stepMap = new Map();
  const actionVariants = [];

  for (const entry of schemaEntries) {
    const payload = entry.payload;
    for (const fieldItem of extractFormItems(payload)) {
      const resolved = resolveUniqueField(fieldItem, domSnapshot.fields || []);
      const key = `${fieldItem.stableKey}::${normalizeLookupText(fieldItem.label)}`;
      if (!fieldMap.has(key)) {
        fieldMap.set(key, {
          ...fieldItem,
          fieldid: resolved.fieldid,
          behaviorType: inferFieldBehavior(resolved),
          confidence: scoreFieldCandidate(fieldItem, resolved),
          reasoning: explainFieldResolution(fieldItem, resolved)
        });
      }
    }

    for (const tabItem of extractTabItems(payload)) {
      try {
        const resolved = resolveUniqueTab(tabItem, domSnapshot.tabs || []);
        const key = `${normalizeLookupText(tabItem.label)}::${normalizeFieldKey(tabItem.divCode)}`;
        if (!tabMap.has(key)) {
          tabMap.set(key, {
            ...tabItem,
            fieldid: resolved.fieldid,
            behaviorType: 'tab',
            active: Boolean(resolved.active),
            confidence: scoreTabCandidate(tabItem, resolved),
            reasoning: explainTabResolution(tabItem, resolved)
          });
        }
      } catch (error) {
        if (!(error instanceof MappingError)) {
          throw error;
        }
      }
    }

    for (const stepItem of extractStepItems(payload)) {
      try {
        const resolved = resolveUniqueStep(stepItem, domSnapshot.steps || []);
        const key = `${normalizeLookupText(stepItem.label)}::${normalizeLookupText(stepItem.stepValue || stepItem.stepCode || stepItem.stableKey)}`;
        if (!stepMap.has(key)) {
          stepMap.set(key, {
            ...stepItem,
            fieldid: resolved.fieldid,
            behaviorType: 'step',
            active: Boolean(resolved.active),
            confidence: scoreStepCandidate(stepItem, resolved),
            reasoning: explainStepResolution(stepItem, resolved)
          });
        }
      } catch (error) {
        if (!(error instanceof MappingError)) {
          throw error;
        }
      }
    }
  }

  const currentStep = [...stepMap.values()].find((step) => step.active) || null;

  for (const entry of schemaEntries) {
    const payload = entry.payload;

    for (const actionItem of [...extractLeafActions(payload), ...extractBtnSource(payload)]) {
      if (!(actionItem.visible === 1 && actionItem.enabled === 1)) {
        continue;
      }
      try {
        const resolved = resolveUniqueAction(actionItem, domSnapshot.actions || []);
        storeResolvedAction(actionMap, actionItem, resolved);
      } catch (error) {
        if (!(error instanceof MappingNotFoundError)) {
          throw error;
        }
      }
    }

    for (const variant of extractActionVariants(payload)) {
      if (currentStep && !actionVariantMatchesStep(variant, currentStep)) {
        continue;
      }

      const resolvedActions = [];
      for (const actionItem of variant.actions) {
        if (!(actionItem.visible === 1 && actionItem.enabled === 1)) {
          continue;
        }
        try {
          const resolved = resolveUniqueAction(actionItem, domSnapshot.actions || []);
          const resolvedAction = buildResolvedAction(actionItem, resolved);
          resolvedActions.push(resolvedAction);
          storeResolvedAction(actionMap, actionItem, resolved);
        } catch (error) {
          if (!(error instanceof MappingError)) {
            throw error;
          }
        }
      }

      if (resolvedActions.length > 0) {
        actionVariants.push({
          variantCode: variant.variantCode,
          conditionText: variant.conditionText,
          stepValues: [...variant.stepValues],
          rowConditions: [...variant.rowConditions],
          actions: resolvedActions
        });
      }
    }
  }

  return new RuntimeMapping({
    fields: [...fieldMap.values()],
    actions: [...actionMap.values()],
    tabs: [...tabMap.values()],
    steps: [...stepMap.values()],
    actionVariants
  });
}

function buildResolvedAction(actionItem, candidate) {
  return {
    ...actionItem,
    fieldid: candidate.fieldid,
    methodName: translateActionLabelToMethodName(actionItem.label),
    behaviorType: inferActionBehavior(actionItem, candidate),
    confidence: scoreActionCandidate(actionItem, candidate),
    reasoning: explainActionResolution(actionItem, candidate)
  };
}

function storeResolvedAction(actionMap, actionItem, candidate) {
  const key = `${normalizeLookupText(actionItem.label)}::${normalizeFieldKey(actionItem.divCode || actionItem.name || actionItem.stableKey)}`;
  const nextAction = buildResolvedAction(actionItem, candidate);
  const existing = actionMap.get(key);

  if (
    existing &&
    (!nextAction.actionRole || nextAction.actionRole === 'generic') &&
    existing.actionRole &&
    existing.actionRole !== 'generic'
  ) {
    nextAction.actionRole = existing.actionRole;
    if (nextAction.behaviorType === 'button' && existing.actionRole === 'footer') {
      nextAction.behaviorType = 'footer_button';
    }
  }

  if (
    existing &&
    existing.sourceType === 'btnSource' &&
    nextAction.sourceType !== 'btnSource' &&
    nextAction.actionRole &&
    nextAction.actionRole !== 'generic'
  ) {
    existing.actionRole = nextAction.actionRole;
    if (existing.behaviorType === 'button' && nextAction.actionRole === 'footer') {
      existing.behaviorType = 'footer_button';
    }
  }

  if (!existing || preferAction(nextAction, existing)) {
    actionMap.set(key, nextAction);
  }
}

function preferAction(nextAction, existing) {
  if (Boolean(nextAction.variantCode) !== Boolean(existing.variantCode)) {
    return Boolean(nextAction.variantCode);
  }
  if (existing.sourceType !== 'btnSource' && nextAction.sourceType === 'btnSource') {
    return true;
  }
  return false;
}

function inferFieldBehavior(candidate) {
  const tagName = String(candidate.tagName || '').toLowerCase();
  const inputType = String(candidate.inputType || '').toLowerCase();
  const className = String(candidate.className || '').toLowerCase();
  const fieldid = String(candidate.fieldid || '').toLowerCase();
  if (tagName === 'select') {
    return 'native_select';
  }
  if (fieldid.includes('search_input') || className.includes('select')) {
    return 'search_select';
  }
  if (inputType.includes('date') || fieldid.includes('date')) {
    return 'date_input';
  }
  if (tagName === 'textarea') {
    return 'textarea';
  }
  return 'text_input';
}

function inferActionBehavior(actionItem, candidate) {
  const role = String(candidate.role || '').toLowerCase();
  const className = String(candidate.className || '').toLowerCase();
  if (role === 'menuitem') {
    return 'menuitem';
  }
  if (className.includes('dropdown-trigger')) {
    return 'dropdown_trigger';
  }
  if (actionItem.actionRole === 'footer') {
    return 'footer_button';
  }
  return 'button';
}

function actionAliasMatches(actionItem, alias) {
  const lookupKey = normalizeLookupText(alias) || normalizeFieldKey(alias);
  return [
    actionItem.label,
    actionItem.stableKey,
    actionItem.name,
    actionItem.divCode,
    actionItem.variantCode
  ].some((candidate) => (normalizeLookupText(candidate) || normalizeFieldKey(candidate)) === lookupKey);
}

function actionVariantMatchesStep(variant, stepItem) {
  if (!variant.stepValues || variant.stepValues.length === 0) {
    return true;
  }
  const stepAliases = new Set([
    normalizeLookupText(stepItem.label),
    normalizeLookupText(stepItem.stableKey),
    normalizeLookupText(stepItem.stepValue),
    normalizeLookupText(stepItem.stepCode),
    normalizeFieldKey(stepItem.stableKey),
    normalizeFieldKey(stepItem.stepValue),
    normalizeFieldKey(stepItem.stepCode)
  ]);
  return variant.stepValues.some(
    (value) => stepAliases.has(normalizeLookupText(value)) || stepAliases.has(normalizeFieldKey(value))
  );
}

function rowConditionMatches(currentValue, condition) {
  const current = normalizeLookupText(currentValue);
  const expectedValues = splitConditionValues(condition.value).map((value) => normalizeLookupText(value));
  const operator = String(condition.operator || '').trim().toLowerCase();

  if (['!=', '<>', 'ne'].includes(operator)) {
    return !expectedValues.includes(current);
  }
  if (['in', 'contains', '包含'].includes(operator)) {
    return expectedValues.includes(current);
  }
  return expectedValues.includes(current);
}

function matchesRowContext(variant, rowContext = null) {
  if (!variant.rowConditions || variant.rowConditions.length === 0) {
    return true;
  }
  if (!rowContext) {
    return false;
  }

  const normalizedContext = new Map();
  for (const [key, value] of Object.entries(rowContext)) {
    const normalizedKey = normalizeLookupText(key) || normalizeFieldKey(key);
    if (normalizedKey) {
      normalizedContext.set(normalizedKey, String(value));
    }
  }

  for (const condition of variant.rowConditions) {
    const contextKey = normalizeLookupText(condition.fieldKey) || normalizeFieldKey(condition.fieldKey);
    const currentValue = normalizedContext.get(contextKey);
    if (currentValue == null) {
      return false;
    }
    if (!rowConditionMatches(currentValue, condition)) {
      return false;
    }
  }
  return true;
}

function explainFieldResolution(fieldItem, candidate) {
  const reasons = [`field '${fieldItem.label}' matched runtime fieldid '${candidate.fieldid}'`];
  if (normalizeLookupText(candidate.labelText) === normalizeLookupText(fieldItem.label)) {
    reasons.push('runtime label matched schema label');
  }
  reasons.push(`detected behavior: ${inferFieldBehavior(candidate)}`);
  return reasons;
}

function explainActionResolution(actionItem, candidate) {
  const reasons = [`action '${actionItem.label}' matched runtime fieldid '${candidate.fieldid}'`];
  if (normalizeLookupText(candidate.text) === normalizeLookupText(actionItem.label)) {
    reasons.push('runtime action text matched schema label');
  }
  reasons.push(`detected behavior: ${inferActionBehavior(actionItem, candidate)}`);
  return reasons;
}

function explainTabResolution(tabItem, candidate) {
  const reasons = [`tab '${tabItem.label}' matched runtime fieldid '${candidate.fieldid}'`];
  if (normalizeLookupText(candidate.text) === normalizeLookupText(tabItem.label)) {
    reasons.push('runtime tab text matched schema label');
  }
  return reasons;
}

function explainStepResolution(stepItem, candidate) {
  const reasons = [`step '${stepItem.label}' matched runtime fieldid '${candidate.fieldid}'`];
  if (normalizeLookupText(candidate.text) === normalizeLookupText(stepItem.label)) {
    reasons.push('runtime step text matched schema label');
  }
  return reasons;
}

module.exports = {
  MappingError,
  MappingConflictError,
  MappingNotFoundError,
  RuntimeMapping,
  buildMapping,
  collectDomSnapshot,
  normalizeFieldKey,
  normalizeLookupText,
  translateActionLabelToMethodName
};
