package x
func AlphaGo() {
  ch := make(chan int)
  go func() { ch <- 1 }()
  <-ch
}
