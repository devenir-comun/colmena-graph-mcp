package x
type AlphaBox[T any] struct{ v T }
func (b *AlphaBox[T]) Get() T { return b.v }
