function gammaOuter() {
  const inner = () => { return 1; };
  return inner();
}
