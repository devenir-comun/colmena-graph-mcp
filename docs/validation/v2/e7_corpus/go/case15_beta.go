package x
type BetaBox[T any] struct{ v T }
func (b *BetaBox[T]) Get() T { return b.v }
