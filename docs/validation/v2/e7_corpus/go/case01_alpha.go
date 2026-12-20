package x
type Alpha struct{}
func (a *Alpha) Run() int { return a.finish() }
func (a *Alpha) finish() int { return 1 }
