function alphaOuter() {
  const inner = () => { return 1; };
  return inner();
}
