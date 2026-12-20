function betaOuter() {
  const inner = () => { return 1; };
  return inner();
}
