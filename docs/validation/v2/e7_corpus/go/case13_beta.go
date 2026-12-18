package x
func BetaDefer() (err error) {
  defer func() { err = nil }()
  return nil
}
