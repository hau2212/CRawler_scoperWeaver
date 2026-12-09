package apiinventory

import (
	"mime"
	"strings"
)

// classify is deliberately advisory. Metadata cannot prove a route is an API,
// or a role is authorized. No class is a reason to delete captured evidence.
func classify(path, contentType string, status int) (Class, string) {
	if status == 101 || contentType == "text/event-stream" {
		return Stream, "stream_or_upgrade"
	}
	if strings.HasPrefix(contentType, "image/") || strings.HasPrefix(contentType, "font/") ||
		strings.HasPrefix(contentType, "audio/") || strings.HasPrefix(contentType, "video/") ||
		contentType == "text/css" || contentType == "application/javascript" ||
		contentType == "text/javascript" || contentType == "application/wasm" {
		return StaticResource, "resource_media_type"
	}
	if contentType == "application/json" || strings.HasSuffix(contentType, "+json") ||
		contentType == "application/xml" || contentType == "text/xml" || (strings.HasSuffix(contentType, "+xml") && contentType != "application/xhtml+xml") {
		return APICandidate, "structured_response"
	}
	// A path hint can retain failed/redirected API attempts. It is not proof
	// of success or the existence of an authorized endpoint.
	for _, part := range strings.Split(path, "/") {
		switch strings.ToLower(part) {
		case "api", "graphql", "rpc", "rest":
			return APICandidate, "api_path_hint"
		}
	}
	if contentType == "text/html" || contentType == "application/xhtml+xml" {
		return Document, "document_media_type"
	}
	return Unknown, "insufficient_metadata"
}

func mediaType(raw string) string {
	m, _, err := mime.ParseMediaType(raw)
	if err != nil {
		return ""
	}
	return strings.ToLower(m)
}
