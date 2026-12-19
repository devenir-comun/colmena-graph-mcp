package x
func BetaGo() {
  ch := make(chan int)
  go func() { ch <- 1 }()
  <-ch
}
