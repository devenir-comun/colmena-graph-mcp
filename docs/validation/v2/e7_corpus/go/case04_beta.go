package x
func BetaMake() func() int {
  n := 0
  return func() int { n++; return n }
}
