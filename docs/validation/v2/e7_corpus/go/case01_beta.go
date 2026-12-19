package x
type Beta struct{}
func (a *Beta) Run() int { return a.finish() }
func (a *Beta) finish() int { return 1 }
