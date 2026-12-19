package x
func GammaDefer() (err error) {
  defer func() { err = nil }()
  return nil
}
