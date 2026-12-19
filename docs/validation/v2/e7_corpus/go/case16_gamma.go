package x
func GammaSwitch(v any) int {
  switch x := v.(type) {
  case int:
    return x
  default:
    return 0
  }
}
