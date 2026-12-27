// Test doubles for the three GeckoView dispatches. The transfer methods are
// extracted verbatim from the guarded Firefox source before compiling this test.
int OnStartRequest(nsIRequest*);
int OnDataAvailable(nsIRequest*, nsIInputStream*, uint64_t, uint32_t);
int OnStopRequest(nsIRequest*, int);
int delivered = -1;
int completions = 0;
nsIRequest* request = nullptr;

int DispatchExternalResponse(nsCOMPtr<nsIChannel> channel, ExternalResponseDecisionCallback* cb) {
  request = channel.get();
  if (mode == "sync-approve-error" || mode == "sync-reject-error") {
    HandleDecision(channel.get(), DecisionType::Initial, mode == "sync-approve-error");
    return NS_ERROR_FAILURE;
  }
  return mode == "dispatch-failure" ? NS_ERROR_FAILURE : NS_OK;
}
int DispatchProgress(nsIRequest* req) {
  return mode == "progress-error" ? NS_ERROR_FAILURE : NS_OK;
}
int DispatchCompletion(bool success) {
  assert(mState == CaptureState::Ended && mCaptureHandle && !mCapturedResponseStream);
  assert(++completions == 1);
  delivered = success ? 1 : 0;
  if (mode == "completion-reentrant") {
    HandleDecision(request, DecisionType::Initial, false);
    HandleDecision(request, DecisionType::Progress, false);
    OnStopRequest(request, NS_ERROR_FAILURE);
  }
  return mode == "completion-error" ? NS_ERROR_FAILURE : NS_OK;
}
