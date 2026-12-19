package x
type Alpha interface { Do() int }
type implAlpha struct{}
func (i *implAlpha) Do() int { return 1 }
