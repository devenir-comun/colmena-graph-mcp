package x
type GammaBox[T any] struct{ v T }
func (b *GammaBox[T]) Get() T { return b.v }
