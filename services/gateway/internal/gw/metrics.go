package gw

import (
	"fmt"
	"io"
	"sort"
	"sync"
	"time"
)

// Minimal Prometheus text exposition (no external dependency).
type Metrics struct {
	mu      sync.Mutex
	counts  map[string]uint64
	buckets []float64
	hist    map[string][]uint64
	sums    map[string]float64
	totals  map[string]uint64
}

func NewMetrics() *Metrics {
	return &Metrics{counts: map[string]uint64{}, buckets: []float64{0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10},
		hist: map[string][]uint64{}, sums: map[string]float64{}, totals: map[string]uint64{}}
}

func (m *Metrics) Inc(name string, labels string) {
	m.mu.Lock()
	m.counts[fmt.Sprintf("%s{%s}", name, labels)]++
	m.mu.Unlock()
}

func (m *Metrics) Observe(route string, d time.Duration) {
	s := d.Seconds()
	m.mu.Lock()
	defer m.mu.Unlock()
	h, ok := m.hist[route]
	if !ok {
		h = make([]uint64, len(m.buckets))
		m.hist[route] = h
	}
	for i, b := range m.buckets {
		if s <= b {
			h[i]++
		}
	}
	m.sums[route] += s
	m.totals[route]++
}

func (m *Metrics) Write(w io.Writer) {
	m.mu.Lock()
	defer m.mu.Unlock()
	keys := make([]string, 0, len(m.counts))
	for k := range m.counts {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	fmt.Fprintln(w, "# TYPE as_gateway_requests_total counter")
	for _, k := range keys {
		fmt.Fprintf(w, "%s %d\n", k, m.counts[k])
	}
	fmt.Fprintln(w, "# TYPE as_gateway_request_seconds histogram")
	for route, h := range m.hist {
		for i, b := range m.buckets {
			fmt.Fprintf(w, "as_gateway_request_seconds_bucket{route=%q,le=\"%g\"} %d\n", route, b, h[i])
		}
		fmt.Fprintf(w, "as_gateway_request_seconds_bucket{route=%q,le=\"+Inf\"} %d\n", route, m.totals[route])
		fmt.Fprintf(w, "as_gateway_request_seconds_sum{route=%q} %f\n", route, m.sums[route])
		fmt.Fprintf(w, "as_gateway_request_seconds_count{route=%q} %d\n", route, m.totals[route])
	}
}
