// Shared configuration for the T&C Analyzer extension.
// Change BACKEND_URL here if your FastAPI server runs on a different host/port.
// (The backend defaults to port 8090 in this project.)
window.TCA_CONFIG = {
  BACKEND_URL: "http://localhost:8090",
  ANALYZE_TEXT_ENDPOINT: "/api/analyze-text",
  HEALTH_ENDPOINT: "/api/health",
  // minimum characters of page text before we consider it a real T&C document
  MIN_TEXT_LENGTH: 400,
  // keywords that hint a page is a Terms/Policy document (for auto-detection)
  TC_HINTS: [
    "terms and conditions", "terms of service", "terms of use",
    "privacy policy", "user agreement", "end user license",
    "cookie policy", "acceptable use", "data policy", "eula"
  ]
};
