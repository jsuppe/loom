// sync_worker.cpp — consumes fetchWithRetry to pull endpoint bodies
// into a local cache.
//
// SyncWorker is one of the consumers of the BackoffLoop layer; it
// expects fetchWithRetry to either return a body or std::nullopt and
// never throw std::runtime_error.
#include "backoff_loop.hpp"
#include "retry.hpp"

#include <optional>
#include <string>
#include <unordered_map>


struct Endpoint {
    std::string key;
    std::string url;
};


class SyncWorker {
public:
    // Pull the endpoint's body into cache_. On exhaustion fetchWithRetry
    // returns nullopt; we record the gap and move on. We do NOT wrap
    // the call in try/catch because fetchWithRetry's contract is
    // no-throw for the std::runtime_error path.
    void pull(const Endpoint& ep) {
        auto data = fetchWithRetry(ep.url);
        if (data) {
            cache_.insert({ep.key, *data});
        } else {
            misses_[ep.key] += 1;
        }
    }

    bool has(const std::string& key) const {
        return cache_.find(key) != cache_.end();
    }

    int missCount(const std::string& key) const {
        auto it = misses_.find(key);
        return it == misses_.end() ? 0 : it->second;
    }

private:
    std::unordered_map<std::string, std::string> cache_;
    std::unordered_map<std::string, int> misses_;
};
