import { JSDOM } from 'jsdom';

function initDomOnce() {
  if (globalThis.__ACTIONPULSE_DOM_READY__) {
    return globalThis.window;
  }
  globalThis.__ACTIONPULSE_DOM_READY__ = true;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;

  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
    url: 'http://localhost:5173/dashboard',
    pretendToBeVisual: true,
  });

  const { window } = dom;
  const assignGlobal = (key, value) => {
    Object.defineProperty(globalThis, key, {
      configurable: true,
      writable: true,
      value,
    });
  };

  assignGlobal('window', window);
  assignGlobal('document', window.document);
  assignGlobal('localStorage', window.localStorage);
  assignGlobal('sessionStorage', window.sessionStorage);
  assignGlobal('location', window.location);
  assignGlobal('history', window.history);
  assignGlobal('HTMLElement', window.HTMLElement);
  assignGlobal('HTMLDialogElement', window.HTMLDialogElement);
  assignGlobal('HTMLInputElement', window.HTMLInputElement);
  assignGlobal('HTMLTextAreaElement', window.HTMLTextAreaElement);
  assignGlobal('HTMLSelectElement', window.HTMLSelectElement);
  assignGlobal('HTMLFormElement', window.HTMLFormElement);
  assignGlobal('Node', window.Node);
  assignGlobal('Element', window.Element);
  assignGlobal('Event', window.Event);
  assignGlobal('CustomEvent', window.CustomEvent);
  assignGlobal('KeyboardEvent', window.KeyboardEvent);
  assignGlobal('MouseEvent', window.MouseEvent);

  if (typeof globalThis.navigator === 'undefined') {
    assignGlobal('navigator', window.navigator);
  }
  if (!window.navigator.clipboard) {
    Object.defineProperty(window.navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async () => {} },
    });
  }
  if (globalThis.navigator && !globalThis.navigator.clipboard) {
    try {
      Object.defineProperty(globalThis.navigator, 'clipboard', {
        configurable: true,
        value: window.navigator.clipboard,
      });
    } catch {
      // ignore read-only navigator properties
    }
  }

  window.matchMedia = window.matchMedia || (() => ({
    matches: false,
    media: '',
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }));
  window.scrollTo = () => {};
  window.confirm = () => true;

  if (typeof window.HTMLDialogElement !== 'undefined') {
    window.HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    window.HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
  }

  if (typeof globalThis.ResizeObserver === 'undefined') {
    assignGlobal('ResizeObserver', class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
  }
  if (typeof globalThis.IntersectionObserver === 'undefined') {
    assignGlobal('IntersectionObserver', class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
  }

  return window;
}

// Initialize DOM BEFORE importing React / react-dom/client so canUseDOM is true.
initDomOnce();

const ReactMod = await import('react');
const ReactDomClientMod = await import('react-dom/client');
const React = ReactMod.default ?? ReactMod;
const { act } = ReactMod;
const { createRoot } = ReactDomClientMod;

export function ensureDom() {
  return initDomOnce();
}

export function resetDom(url = 'http://localhost:5173/dashboard') {
  const win = ensureDom();
  win.history.replaceState({}, '', url);
  win.localStorage.clear();
  win.sessionStorage.clear();
  win.document.body.innerHTML = '<div id="root"></div>';
  win.document.body.style.overflow = '';
  return win;
}

export async function mount(element) {
  ensureDom();
  const container = document.createElement('div');
  document.body.appendChild(container);
  let root;
  await act(async () => {
    root = createRoot(container);
    root.render(element);
  });
  return {
    container,
    async rerender(nextElement) {
      await act(async () => {
        root.render(nextElement);
      });
    },
    async unmount() {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

export async function setInputValue(input, value) {
  const proto =
    input instanceof HTMLTextAreaElement
      ? window.HTMLTextAreaElement.prototype
      : input instanceof HTMLSelectElement
      ? window.HTMLSelectElement.prototype
      : window.HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
  await act(async () => {
    if (descriptor?.set) {
      descriptor.set.call(input, value);
    } else {
      input.value = value;
    }
    input.dispatchEvent(new window.Event('input', { bubbles: true }));
    input.dispatchEvent(new window.Event('change', { bubbles: true }));
  });
}

export async function clickElement(el) {
  await act(async () => {
    el.dispatchEvent(new window.MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    el.click();
  });
}

export async function submitForm(form) {
  await act(async () => {
    form.dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
  });
}

export async function flushPromises(ticks = 4) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

export { React, act };
