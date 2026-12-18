int gamma_outer() {
  auto inner = []() { return 1; };
  return inner();
}
