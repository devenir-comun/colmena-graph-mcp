fun betaOuter(): Int {
  fun innerBeta(): Int = 1
  return innerBeta()
}
