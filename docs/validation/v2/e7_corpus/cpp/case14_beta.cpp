int beta_outer() {
  auto inner = []() { return 1; };
  return inner();
}
