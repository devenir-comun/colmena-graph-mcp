export function alphaNested() {
  function innerAlpha() { return 2; }
  return innerAlpha();
}
