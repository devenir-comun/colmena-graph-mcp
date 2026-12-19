package x
type Beta interface { Do() int }
type implBeta struct{}
func (i *implBeta) Do() int { return 1 }
