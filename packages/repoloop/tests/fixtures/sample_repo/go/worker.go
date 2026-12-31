package worker

import "fmt"

// Runner executes background jobs.
type Runner interface {
	Run(jobID string) error
}

type JobWorker struct {
	Name string
}

func (w *JobWorker) Run(jobID string) error {
	fmt.Println(w.Name, jobID)
	return nil
}

func NewWorker(name string) *JobWorker {
	return &JobWorker{Name: name}
}
