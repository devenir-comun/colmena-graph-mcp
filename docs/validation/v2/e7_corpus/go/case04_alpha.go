package x
func AlphaMake() func() int {
  n := 0
  return func() int { n++; return n }
}
