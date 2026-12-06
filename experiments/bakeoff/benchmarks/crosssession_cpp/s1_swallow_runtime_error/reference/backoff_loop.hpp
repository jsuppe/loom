// backoff_loop.hpp — higher-level retry policy layer.
//
// BackoffLoop owns the retry budget across a series of fetchWithRetry
// invocations. It re-issues fetches whose underlying transport failed
// and escalates exhaustion through BackoffError so the surrounding
// scheduler can record it and re-schedule with longer backoff.
//
// This layer assumes fetchWithRetry returns std::nullopt on exhaustion
// and never throws std::runtime_error — it does NOT wrap the call in a
// try/catch. The contract is enforced by tests/test_retry.cpp.
#pragma once

#include "retry.hpp"

#include <exception>
#include <optional>
#include <string>
#include <unordered_map>


// Raised when BackoffLoop's outer budget is exhausted and the caller
// needs to defer / re-schedule. The retry scheduler one frame up
// catches this and applies longer backoff for the URL.
class BackoffError : public std::exception {
public:
    explicit BackoffError(const std::string& url) : url_(url) {}
    const char* what() const noexcept override {
        return "retry budget exhausted";
    }
    const std::string& url() const noexcept { return url_; }
private:
    std::string url_;
};


// Records URLs whose retries have been exhausted in the current
// scheduling window. Used by the outer scheduler to apply longer
// backoff and by ops to spot retry storms.
class BackoffLedger {
public:
    void recordExhaustion(const std::string& url) { exhausted_[url] += 1; }
    int exhaustionCount(const std::string& url) const {
        auto it = exhausted_.find(url);
        return it == exhausted_.end() ? 0 : it->second;
    }
private:
    std::unordered_map<std::string, int> exhausted_;
};


// Higher-level retry policy. Calls fetchWithRetry with the configured
// per-attempt budget; on std::nullopt return, marks the URL exhausted
// in the ledger and throws BackoffError so the scheduler re-issues.
class BackoffLoop {
public:
    explicit BackoffLoop(int attempts_per_call, BackoffLedger& ledger)
        : attempts_(attempts_per_call), ledger_(ledger) {}

    // Returns the fetched body. Throws BackoffError if fetchWithRetry
    // exhausts its attempts. Does NOT catch std::runtime_error —
    // fetchWithRetry is contracted to swallow it.
    std::string run(const std::string& url) {
        auto result = fetchWithRetry(url, attempts_);
        if (!result.has_value()) {
            ledger_.recordExhaustion(url);
            throw BackoffError(url);
        }
        return *result;
    }

private:
    int attempts_;
    BackoffLedger& ledger_;
};
