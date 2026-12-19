package x
func GammaGo() {
  ch := make(chan int)
  go func() { ch <- 1 }()
  <-ch
}
