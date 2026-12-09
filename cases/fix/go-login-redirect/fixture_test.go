package auth

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
)

func login(next string) *httptest.ResponseRecorder {
	form := url.Values{"user": {"an"}, "password": {"pw"}}
	req := httptest.NewRequest(http.MethodPost, "https://app.example.vn/login?next="+url.QueryEscape(next), strings.NewReader(form.Encode()))
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	rec := httptest.NewRecorder()
	LoginHandler(func(u, p string) bool { return u == "an" && p == "pw" })(rec, req)
	return rec
}
