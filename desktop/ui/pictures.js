function pictureStore() {
  const known = new Map();
  return {
    get: name => known.get(name),
    ask: name => known.set(name, null),
    drop: name => known.delete(name),
    put(name, src) {
      if (!known.has(name)) return false;
      known.set(name, src);
      return true;
    },
    unask() {
      for (const [name, src] of known) if (src === null) known.delete(name);
    },
    keep(names) {
      for (const name of known.keys()) if (!names.has(name)) known.delete(name);
    },
  };
}
