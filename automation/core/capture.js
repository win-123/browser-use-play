const DEFAULT_URL_KEYWORDS = [
  'matchingtemplate',
  'btnsource',
  'buttonsource'
];

class CaptureError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = 'CaptureError';
    this.details = details;
  }
}

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function hasUidataPayload(payload) {
  if (!isObject(payload)) {
    return false;
  }

  const uidata = payload?.data?.uidata ?? payload?.uidata;
  return Array.isArray(uidata) && uidata.length > 0;
}

function hasBtnSourcePayload(payload) {
  if (!payload) {
    return false;
  }

  const stack = [payload];
  while (stack.length > 0) {
    const current = stack.pop();
    if (Array.isArray(current)) {
      for (const item of current) {
        stack.push(item);
      }
      continue;
    }

    if (!isObject(current)) {
      continue;
    }

    for (const [key, value] of Object.entries(current)) {
      if (key.toLowerCase() === 'btnsource' && Array.isArray(value)) {
        return true;
      }
      if (isObject(value) || Array.isArray(value)) {
        stack.push(value);
      }
    }
  }

  return false;
}

function isSupportedSchemaPayload(payload) {
  return hasUidataPayload(payload) || hasBtnSourcePayload(payload);
}

class JsonCapture {
  constructor(options = {}) {
    this.urlKeywords = (options.urlKeywords || DEFAULT_URL_KEYWORDS).map((item) =>
      String(item).toLowerCase()
    );
    this.entries = [];
    this.page = null;
    this._responseHandler = null;
  }

  attach(page) {
    if (!page) {
      throw new CaptureError('attach(page) requires a Playwright page instance');
    }

    if (this.page && this._responseHandler) {
      return;
    }

    this.page = page;
    this._responseHandler = async (response) => {
      try {
        await this.captureResponse(response);
      } catch (error) {
        console.warn('[capture] failed to process response:', error.message);
      }
    };
    this.page.on('response', this._responseHandler);
  }

  detach() {
    if (this.page && this._responseHandler) {
      this.page.off('response', this._responseHandler);
    }
    this.page = null;
    this._responseHandler = null;
  }

  clear() {
    this.entries = [];
  }

  getEntries() {
    return [...this.entries];
  }

  async captureResponse(response) {
    if (!response || !this._shouldCapture(response)) {
      return false;
    }

    let payload;
    try {
      payload = await response.json();
    } catch (_error) {
      return false;
    }

    return this.ingest(payload, {
      url: response.url(),
      source: 'network'
    });
  }

  ingest(payload, meta = {}) {
    if (!isSupportedSchemaPayload(payload)) {
      return false;
    }

    this.entries.push({
      payload,
      url: meta.url || '',
      source: meta.source || 'manual',
      capturedAt: new Date().toISOString()
    });
    return true;
  }

  _shouldCapture(response) {
    const url = String(response.url() || '').toLowerCase();
    if (this.urlKeywords.some((keyword) => url.includes(keyword))) {
      return true;
    }

    const request = response.request();
    const resourceType = String(request.resourceType() || '').toLowerCase();
    if (!['xhr', 'fetch'].includes(resourceType)) {
      return false;
    }

    return this.urlKeywords.some((keyword) => url.includes(keyword));
  }
}

module.exports = {
  CaptureError,
  JsonCapture,
  isSupportedSchemaPayload
};
