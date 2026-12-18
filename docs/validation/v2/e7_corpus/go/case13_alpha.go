package x
func AlphaDefer() (err error) {
  defer func() { err = nil }()
  return nil
}
