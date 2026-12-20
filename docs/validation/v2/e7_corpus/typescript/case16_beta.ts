export function betaNested() {
  function innerBeta() { return 2; }
  return innerBeta();
}
