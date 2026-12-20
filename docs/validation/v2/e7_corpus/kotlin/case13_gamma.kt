fun gammaOuter(): Int {
  fun innerGamma(): Int = 1
  return innerGamma()
}
