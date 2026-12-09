const DEFAULTS = {
  theme: "light",
  locale: "vi-VN",
  notifications: { email: true, push: false, digest: { enabled: true, hour: 8 } },
  dashboard: { widgets: ["sales", "orders"], compact: false },
};

const isPlainObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

export function deepMerge(target, patch) {
  for (const key of Object.keys(patch)) {
    if (key === "__proto__" || key === "constructor" || key === "prototype") continue;
    const value = patch[key];
    if (value === null) {
      delete target[key];
    } else if (isPlainObject(value)) {
      if (!isPlainObject(target[key]) || !Object.hasOwn(target, key)) target[key] = {};
      deepMerge(target[key], value);
    } else {
      target[key] = value;
    }
  }
  return target;
}

export function applyPatch(current, patch) {
  const base = deepMerge(deepMerge({}, DEFAULTS), current || {});
  return deepMerge(base, patch);
}

export function defaults() {
  return deepMerge({}, DEFAULTS);
}
