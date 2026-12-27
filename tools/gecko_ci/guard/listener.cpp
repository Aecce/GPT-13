// Standalone test fixture. Only POSIX I/O and the extracted listener methods
// are real. No Gecko network, JS or platform SDK APIs are linked here.
#include <atomic>
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <fcntl.h>
#include <memory>
#include <set>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>

using nsresult = int;
constexpr int NS_OK = 0, NS_ERROR_FAILURE = 1, NS_BINDING_ABORTED = 2;
constexpr int NS_OS_TEMP_DIR = 0, NS_ERROR_ABORT = 3;
#define NS_IMETHODIMP int
#define NS_FAILED(value) ((value) != 0)
#define NS_SUCCEEDED(value) ((value) == 0)
#define NS_ENSURE_SUCCESS(rv, err) do { if (NS_FAILED(rv)) return err; } while (false)
#define NS_ENSURE_TRUE(pred, err) do { if (!(pred)) return err; } while (false)
#define getter_AddRefs(out) (out)
#define AssertIsOnMainThread() ((void)0)
static std::string mode, path;
static bool armed = false;
static int swaps = 0;
static int now = 0;
struct TimeStamp {
  int ms = 0;
  static TimeStamp Now() { return {now}; }
  int operator-(TimeStamp earlier) const { return ms - earlier.ms; }
};
struct TimeDuration {
  int ms;
  static TimeDuration FromMilliseconds(int ms) { return {ms}; }
  operator int() const { return ms; }
};
enum MemoryOrdering { Relaxed };
template <typename T, MemoryOrdering> using Atomic = std::atomic<T>;
template <typename T> using nsCOMPtr = std::shared_ptr<T>;

int fdCount() {
  int n = 0;
  for (int f = 0; f < 256; ++f) n += fcntl(f, F_GETFD) >= 0;
  return n;
}
void replaceName() {
  assert(rename(path.c_str(), "original") == 0);
  const int f = open(path.c_str(), O_EXCL|O_WRONLY|O_CREAT, 0600);
  assert(f >= 0 && write(f, "other", 5) == 5 && close(f) == 0);
  ++swaps;
}
void expectBytes(const std::string& at, const std::string& expected) {
  const int f = open(at.c_str(), O_RDONLY | O_NOFOLLOW);
  char buf[64] = {};
  assert(f >= 0 && read(f, buf, sizeof(buf)) == (ssize_t) expected.size());
  assert(close(f) == 0 && expected == buf);
}
int guardedStat(const char* name, struct stat* snapshot) {
  int rc = lstat(name, snapshot);
  if (rc == 0 && armed) {
    armed = false;
    assert(name == path);
    replaceName();  // Place an unrelated regular file after the last check.
  }
  return rc;
}
int createTemp(char* name) {
  if (mode == "mkstemp-error") return -1;
  const int fd = mkstemp(name);
  assert(fd >= 0);
  path = name;
  if (mode == "swap-at-open") replaceName();
  return fd;
}
int setFlags(int f, int cmd, int flags) {
  return mode == "cloexec-error" ? -1 : fcntl(f, cmd, flags);
}
struct nsAutoCString {
  std::string s;
  const char* get() const { return s.c_str(); }
  char* BeginWriting() { return s.data(); }
  void AssignLiteral(const char* p) { s = p; }
  void AppendLiteral(const char* p) { s += p; }
  void AppendInt(uint64_t n) { s += std::to_string(n); }
};
struct FD {
  int value;
  FD(int f = -1) : value(f) {}
  FD(std::nullptr_t) : value(-1) {}
  operator int() const { return value; }
  bool operator!=(std::nullptr_t) const { return value != -1; }
  bool operator==(const FD& o) const { return value == o.value; }
};
struct CloseFD {
  using pointer = FD;
  void operator()(FD fd) const { if (fd != nullptr) assert(close(fd) == 0); }
};
using UniqueFileHandle = std::unique_ptr<int, CloseFD>;
namespace mozilla::ipc {
struct FileDescriptor {
  UniqueFileHandle fd;
  explicit FileDescriptor(int f) : fd(mode == "dup-error" ? -1 : dup(f)) {}
  bool IsValid() const { return !!fd; }
};
}
struct nsIFile {
  std::string name = ".";
  int AppendNative(const nsAutoCString& leaf) { name += "/" + leaf.s; return 0; }
  int GetNativePath(nsAutoCString& p) { p.s = name; return 0; }
  int InitWithNativePath(const nsAutoCString& p) {
    name = p.s;
    return mode == "init-error";
  }
};
int NS_GetSpecialDirectory(int, std::shared_ptr<nsIFile>& out) {
  out = std::make_shared<nsIFile>();
  return NS_OK;
}
struct nsIOutputStream {
  UniqueFileHandle fd;
  explicit nsIOutputStream(int f) : fd(f) {}
  int Close() {
    fd.reset();
    if (mode == "swap-at-close") replaceName();
    return mode == "close-error" ? NS_ERROR_FAILURE : NS_OK;
  }
};
int NS_NewLocalFileOutputStream(nsCOMPtr<nsIOutputStream>& out,
                                const mozilla::ipc::FileDescriptor& fd) {
  out = std::make_shared<nsIOutputStream>(dup(fd.fd.get()));
  return mode == "stream-error" || !out->fd;
}
enum Segment { NS_CopySegmentToStream, NS_DiscardSegment };
struct nsIInputStream {
  int ReadSegments(Segment segment, nsCOMPtr<nsIOutputStream> out, uint32_t n,
                   uint32_t* written) {
    if (segment == NS_DiscardSegment) { *written = n; return NS_OK; }
    if (mode == "read-error") return NS_ERROR_FAILURE;
    assert(n == 4 && out);
    *written = mode == "short-write" ? 2 : n;
    assert(write(out->fd.get(), "data", *written) == *written);
    return NS_OK;
  }
};
struct nsIRequest {
  int cancellations = 0, suspends = 0, resumes = 0;
  void GetStatus(int* out) { *out = NS_OK; }
  int Cancel(int) { ++cancellations; return NS_OK; }
  int Suspend() { ++suspends; return mode == "suspend-error"; }
  int Resume() { ++resumes; return mode == "resume-error"; }
};
using nsIChannel = nsIRequest;
nsCOMPtr<nsIChannel> do_QueryInterface(nsIRequest* r) {
  return {r, [](nsIRequest*) {}};
}
namespace nsITransfer { constexpr int DOWNLOAD_FORBIDDEN = 1; }
namespace nsContentSecurityUtils {
int ClassifyDownload(nsCOMPtr<nsIChannel> c) { return mode == "forbidden"; }
}
struct ExternalResponseDecisionCallback {
  template <class T, class U>
  ExternalResponseDecisionCallback(T*, nsIRequest*, U) {}
};
template <class T> struct RefPtr {
  std::unique_ptr<T> value;
  RefPtr(T* p) : value(p) {}
  operator T*() const { return value.get(); }
};

#define lstat guardedStat
#define mkstemp createTemp
#define fcntl setFlags
#include "methods.inc"
#undef lstat
#undef mkstemp
#undef fcntl

using Listener = ExternalResponseListener;
using Decision = Listener::DecisionType;

void runScenario() {
  Listener l;
  nsIRequest req;
  nsIInputStream input;
  auto decide = [&](bool accept) { l.HandleDecision(&req, Decision::Initial, accept); };
  auto progress = [&](bool accept) { l.HandleDecision(&req, Decision::Progress, accept); };
  auto data = [&]() { return l.OnDataAvailable(&req, &input, 0, 4); };
  auto stop = [&](int status) { return l.OnStopRequest(&req, status); };
  auto released = [&]() {
    assert(!l.mCapturedResponseFile && !l.mCaptureHandle && !l.mCapturedResponseStream);
    int delivered = l.delivered, resumed = req.resumes, cancelled = req.cancellations;
    decide(false);
    decide(true);
    progress(false);
    stop(NS_OK);
    assert(req.resumes == resumed && req.cancellations == cancelled && l.delivered == delivered);
  };

  const int start = l.OnStartRequest(&req);
  if (mode == "forbidden") {
    assert(start == NS_OK && req.cancellations == 1 && !req.suspends && path.empty());
    return;
  }
  const bool setupError = mode == "mkstemp-error" || mode == "cloexec-error" ||
      mode == "init-error" || mode == "dup-error" || mode == "stream-error" ||
      mode == "swap-at-open" || mode == "suspend-error" || mode == "dispatch-failure" ||
      mode.starts_with("sync-");
  assert((start != NS_OK) == setupError);
  if (start != NS_OK) {
    if (mode == "mkstemp-error") assert(path.empty());
    else if (mode == "swap-at-open") {
      expectBytes(path, "other");
      expectBytes("original", "");
    } else expectBytes(path, "");
    if (mode.starts_with("sync-") || mode == "dispatch-failure") {
      assert(req.cancellations == 1 && req.resumes == 1 && req.suspends == 1);
    } else {
      assert(!req.resumes && !req.cancellations);
      assert(req.suspends == (mode == "suspend-error"));
    }
    assert(l.delivered == (mode == "sync-approve-error" ? 0 : -1));
    released();
    return;
  }
  assert(req.suspends == 1 && !req.resumes && !req.cancellations);
  assert(fcntl(l.mCaptureHandle.get(), F_GETFD) & FD_CLOEXEC);
  struct stat info = {};
  assert(!stat(path.c_str(), &info) && (info.st_mode & 0777) == 0600);
  assert(l.HasCurrentCapture());
  assert(l.BeginCapturingResponseBody() == NS_ERROR_FAILURE);
  progress(false);
  assert(!req.cancellations);
  if (mode.starts_with("reject-")) {
    if (mode == "reject-regular") replaceName();
    if (mode == "reject-link") assert(!rename(path.c_str(), "first") && !symlink("first", path.c_str()));
    if (mode == "reject-multilink") assert(!link(path.c_str(), "second"));
    if (mode == "reject-gone") assert(!unlink(path.c_str()));
    if (mode == "reject-directory") assert(!rename(path.c_str(), "first") && !mkdir(path.c_str(),0700));
    if (mode == "reject-last-check") {
      armed = true;
      assert(l.HasCurrentCapture() && swaps == 1);
    }
    decide(false);
    assert(req.cancellations == 1 && req.resumes == 1 && l.delivered == -1);
    if (mode == "reject-gone") assert(lstat(path.c_str(), &info) == -1 && errno == ENOENT);
    else if (mode == "reject-link") assert(!lstat(path.c_str(), &info) && S_ISLNK(info.st_mode));
    else if (mode == "reject-directory") assert(!lstat(path.c_str(), &info) && S_ISDIR(info.st_mode));
    else if (swaps) expectBytes(path, "other");
    else expectBytes(path, "");
    released();
    return;
  }
  if (mode == "early-body") {
    assert(data() == NS_ERROR_ABORT && req.cancellations == 1 && req.resumes == 1 && l.delivered == 0);
    expectBytes(path, "");
    released();
    return;
  }
  if (mode == "pending-stop") {
    assert(!stop(NS_OK) && l.delivered == 0);
    expectBytes(path, "");
    released();
    return;
  }
  if (mode == "approve-swap") replaceName();
  if (mode == "approve-multilink") assert(!link(path.c_str(), "second"));
  if (mode == "approve-link") assert(!rename(path.c_str(), "first") && !symlink("first", path.c_str()));
  if (mode == "approve-modified") assert(write(l.mCaptureHandle.get(), "x", 1) == 1);
  if (mode == "approve-last-check") armed = true;
  decide(true);
  assert(req.resumes == 1);
  if ((mode.starts_with("approve-") && !armed && mode != "approve-last-check") ||
      mode == "resume-error") {
    assert(req.cancellations == 1 && l.delivered == 0);
    if (swaps) expectBytes(path, "other");
    else if (mode == "approve-link") assert(!lstat(path.c_str(), &info) && S_ISLNK(info.st_mode));
    else expectBytes(path, mode == "approve-modified" ? "x" : "");
    released();
    return;
  }
  assert(!req.cancellations && l.delivered == -1);
  decide(false);
  decide(true);
  assert(req.resumes == 1 && !req.cancellations);
  if (mode == "progress-error") now += 600;
  if (mode == "swap-before-write") replaceName();
  if (mode == "swap-during-write") armed = true;
  const int readStatus = data();
  if (mode == "read-error" || mode == "short-write" || mode == "progress-error" ||
      mode == "swap-before-write" || mode == "approve-last-check") {
    assert(readStatus != NS_OK && l.delivered == 0);
    if (swaps) {
      expectBytes("original", "");
      expectBytes(path, "other");
    } else expectBytes(path, mode == "short-write" ? "da" : mode == "read-error" ? "" : "data");
    released();
    return;
  }
  assert(readStatus == NS_OK && l.mCapturedBytes == 4);
  if (mode == "success-swap" || mode == "failure-swap" || mode == "progress-swap") replaceName();
  if (mode == "progress-swap" || mode == "progress-reject") {
    progress(mode != "progress-reject");
    assert(req.cancellations == 1 && l.delivered == 0);
  }
  if (mode == "failure-last-check") {
    armed = true;
    assert(l.HasCurrentCapture() && swaps == 1);
  }
  auto rv = stop(mode.starts_with("failure-") ? NS_ERROR_FAILURE : NS_OK);
  assert(rv == (mode == "completion-error" ? NS_ERROR_FAILURE : NS_OK));
  const bool ok = mode == "success" || mode == "completion-reentrant" || mode == "completion-error";
  assert(l.delivered == (ok ? 1 : 0));
  if (swaps) {
    expectBytes("original", "data");
    expectBytes(path, "other");
  } else expectBytes(path, "data");
  released();
}

int main() {
  umask(0077);
  int count = 0;
  const int descriptors = fdCount();
  for (auto scenario : {"forbidden", "mkstemp-error", "cloexec-error", "dup-error",
                        "init-error", "stream-error", "swap-at-open", "suspend-error",
                        "dispatch-failure", "sync-approve-error", "sync-reject-error",
                        "reject-original", "reject-regular", "reject-link", "reject-multilink",
                        "reject-gone", "reject-directory", "reject-last-check", "approve-swap",
                        "approve-link", "approve-multilink", "approve-modified", "approve-last-check",
                        "resume-error", "early-body", "pending-stop", "read-error", "short-write",
                        "swap-before-write", "swap-during-write", "progress-swap", "progress-reject",
                        "progress-error", "failure-original", "failure-swap", "failure-last-check",
                        "success-swap", "swap-at-close", "close-error", "completion-error",
                        "completion-reentrant", "success"}) {
    mode = scenario;
    now = swaps = 0;
    armed = false;
    path.clear();
    assert(!mkdir(scenario,0700) && !chdir(scenario));
    std::printf("test %s ", scenario);
    std::fflush(stdout);
    runScenario();
    assert(fdCount() == descriptors && !armed);
    assert(!chdir(".."));
    std::puts("PASS");
    ++count;
  }
  mode = "sequential";
  std::set<std::string> keys;
  for (int i = 0; i < 128; ++i) {
    Listener l;
    nsIRequest r;
    assert(!l.OnStartRequest(&r));
    assert(keys.insert(path.substr(0,path.find_last_of('-'))).second);
    l.HandleDecision(&r,Decision::Initial,false);
    assert(fdCount() == descriptors);
    assert(!unlink(path.c_str()));  // Fixture removes its own isolated file.
  }
  std::printf("PASS %d scenarios including 128 distinct keys. POSIX and C++ only.\n", count+1);
}
