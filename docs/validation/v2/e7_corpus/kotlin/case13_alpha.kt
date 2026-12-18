fun alphaOuter(): Int {
  fun innerAlpha(): Int = 1
  return innerAlpha()
}
