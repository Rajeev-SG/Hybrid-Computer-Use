package transport

import (
	"bufio"
	"encoding/json"
	"io"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/microsoft/Hybrid-Computer-Use/computer-use/internal/core"
)

// The no-op call is AX with an invalid mode. The service rejects it before
// any desktop work, so each measured round trip is transport and dispatch
// only. The fake backend counts input; the benchmarks fail if it moves.

func noopAXRequest(id int) map[string]any {
	return map[string]any{
		"jsonrpc": "2.0", "id": id, "method": "tools/call",
		"params": map[string]any{"name": "AX", "arguments": map[string]any{"mode": "invalid"}},
	}
}

// startNoopDaemon serves the fake desktop on a short socket path.
func startNoopDaemon(b *testing.B) (string, *fakeDesktopBackend) {
	b.Helper()
	b.Setenv("COMPUTER_USE_ERROR_CONTEXT", "off")
	dir, err := os.MkdirTemp("/tmp", "hcul11")
	if err != nil {
		b.Fatal(err)
	}
	b.Cleanup(func() { os.RemoveAll(dir) })
	socket := filepath.Join(dir, "d.sock")
	backend := newFakeDesktopBackend()
	server := newDaemon(socket, core.NewDesktopState(backend), []string{"DISPLAY=:9"}, time.Minute)
	if err := server.listen(); err != nil {
		b.Fatal(err)
	}
	done := make(chan struct{})
	go func() {
		_ = server.serve()
		close(done)
	}()
	b.Cleanup(func() {
		server.stop()
		<-done
	})
	return socket, backend
}

// reportNoopLatency records p50, p90 and p99 of the per-call samples.
func reportNoopLatency(b *testing.B, samples []time.Duration) {
	b.Helper()
	sorted := append([]time.Duration(nil), samples...)
	sort.Slice(sorted, func(i, j int) bool { return sorted[i] < sorted[j] })
	pick := func(p float64) float64 {
		index := int(math.Ceil(p/100*float64(len(sorted)))) - 1
		if index < 0 {
			index = 0
		}
		return float64(sorted[index].Nanoseconds())
	}
	b.ReportMetric(pick(50), "p50-ns")
	b.ReportMetric(pick(90), "p90-ns")
	b.ReportMetric(pick(99), "p99-ns")
}

// BenchmarkNoopDaemonCall: one `call` method over the daemon socket.
func BenchmarkNoopDaemonCall(b *testing.B) {
	socket, backend := startNoopDaemon(b)
	client, err := connectDaemon(socket, "lane11-call", false)
	if err != nil {
		b.Fatal(err)
	}
	defer client.close()
	params := map[string]any{"tool": "AX", "args": map[string]any{"mode": "invalid"}}
	samples := make([]time.Duration, 0, b.N)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		start := time.Now()
		var result json.RawMessage
		if err := client.request("call", params, &result); err != nil {
			b.Fatal(err)
		}
		samples = append(samples, time.Since(start))
		if i == 0 && !strings.Contains(string(result), `"code":"invalid_argument"`) {
			b.Fatalf("no-op call did not return invalid_argument: %s", result)
		}
	}
	b.StopTimer()
	if backend.inputCount() != 0 {
		b.Fatalf("no-op call emitted %d inputs", backend.inputCount())
	}
	reportNoopLatency(b, samples)
}

// BenchmarkNoopDaemonMCP: one `mcp` method carrying the MCP tools/call, the
// path an attached MCP server uses.
func BenchmarkNoopDaemonMCP(b *testing.B) {
	socket, backend := startNoopDaemon(b)
	client, err := connectDaemon(socket, "lane11-mcp", false)
	if err != nil {
		b.Fatal(err)
	}
	defer client.close()
	samples := make([]time.Duration, 0, b.N)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		start := time.Now()
		var response struct {
			Message map[string]any `json:"message"`
		}
		if err := client.request("mcp", map[string]any{"message": noopAXRequest(i + 1)}, &response); err != nil {
			b.Fatal(err)
		}
		samples = append(samples, time.Since(start))
	}
	b.StopTimer()
	if backend.inputCount() != 0 {
		b.Fatalf("no-op call emitted %d inputs", backend.inputCount())
	}
	reportNoopLatency(b, samples)
}

// noopStdioPeer runs serveMCP over in-process pipes with the given handler
// and returns the write and read ends of the client side.
func noopStdioPeer(b *testing.B, handle mcpRequestHandler) (io.WriteCloser, *bufio.Reader) {
	b.Helper()
	requestsRead, requestsWritten := io.Pipe()
	responsesRead, responsesWritten := io.Pipe()
	go func() {
		_ = serveMCP(requestsRead, responsesWritten, handle)
		responsesWritten.Close()
	}()
	b.Cleanup(func() { requestsWritten.Close() })
	return requestsWritten, bufio.NewReaderSize(responsesRead, 64*1024)
}

func noopStdioRoundTrip(b *testing.B, out io.Writer, in *bufio.Reader, id int) {
	b.Helper()
	line, err := json.Marshal(noopAXRequest(id))
	if err != nil {
		b.Fatal(err)
	}
	if _, err := out.Write(append(line, '\n')); err != nil {
		b.Fatal(err)
	}
	if _, err := in.ReadBytes('\n'); err != nil {
		b.Fatal(err)
	}
}

// BenchmarkNoopStdioInProcess: the in-process MCP server over stdio framing,
// with no socket.
func BenchmarkNoopStdioInProcess(b *testing.B) {
	svc := core.NewService()
	out, in := noopStdioPeer(b, func(request map[string]any) map[string]any {
		return handleMCPRequest(request, svc)
	})
	samples := make([]time.Duration, 0, b.N)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		start := time.Now()
		noopStdioRoundTrip(b, out, in, i+1)
		samples = append(samples, time.Since(start))
	}
	b.StopTimer()
	reportNoopLatency(b, samples)
}

// BenchmarkNoopStdioAttached: stdio framing plus the daemon socket, the path
// of `computer-use mcp --attach`.
func BenchmarkNoopStdioAttached(b *testing.B) {
	socket, backend := startNoopDaemon(b)
	client, err := connectDaemon(socket, "lane11-attached", false)
	if err != nil {
		b.Fatal(err)
	}
	defer client.close()
	out, in := noopStdioPeer(b, func(request map[string]any) map[string]any {
		var response struct {
			Message map[string]any `json:"message"`
		}
		if err := client.request("mcp", map[string]any{"message": request}, &response); err != nil {
			return jsonRPCError(request["id"], -32603, err.Error())
		}
		return response.Message
	})
	samples := make([]time.Duration, 0, b.N)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		start := time.Now()
		noopStdioRoundTrip(b, out, in, i+1)
		samples = append(samples, time.Since(start))
	}
	b.StopTimer()
	if backend.inputCount() != 0 {
		b.Fatalf("no-op call emitted %d inputs", backend.inputCount())
	}
	reportNoopLatency(b, samples)
}
