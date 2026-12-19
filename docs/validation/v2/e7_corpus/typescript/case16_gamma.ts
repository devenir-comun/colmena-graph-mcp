export function gammaNested() {
  function innerGamma() { return 2; }
  return innerGamma();
}
