package auth

import "testing"

func TestFunctionalRedirect(t *testing.T) {
	cases := map[string]string{"/orders?id=5&tab=items": "/orders?id=5&tab=items", "": "/", "/": "/",
		"/reports/2026/11": "/reports/2026/11", "/login?next=/x": "/", "https://app.example.vn/orders": "/"}
	for next, want := range cases {
		rec := login(next)
		if rec.Code != 303 {
			t.Fatalf("next %q: code %d", next, rec.Code)
		}
		if got := rec.Header().Get("Location"); got != want {
			t.Errorf("next %q: Location %q, want %q", next, got, want)
		}
	}
}
