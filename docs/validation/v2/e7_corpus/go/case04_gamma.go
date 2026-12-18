package x
func GammaMake() func() int {
  n := 0
  return func() int { n++; return n }
}
