package com.signedly.helpers;

import java.io.IOException;
import java.io.InputStream;
import java.net.Authenticator;
import java.net.CookieHandler;
import java.net.ProxySelector;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Optional;
import java.util.OptionalLong;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;
import java.util.function.Supplier;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLParameters;

/**
 * Hand-written helper, kept when the SDK is regenerated (.openapi-generator-ignore).
 *
 * <p>An {@link HttpClient} that sends a call refused with 429 and a {@code Retry-After}
 * header (too many calls this minute) again after that many seconds (at most {@code
 * maxWait}), up to {@code retries} times; the last 429 is then returned, and the API
 * method throws it as an {@code ApiException}. A 429 without {@code Retry-After} (this
 * month's test documents are used up) is returned at once. A refused call did nothing,
 * so sending it again is safe, uploads and sends included (their bodies are bytes the
 * client can send twice). Each new try carries a fresh token, since the waits can
 * outlast it. Only {@link #send} retries; {@code sendAsync} is passed through.
 * {@link SignedlyAuth#client} uses it.
 */
public final class RetryingHttpClient extends HttpClient {
  /** How to wait; tests replace it. */
  interface Sleeper {
    void sleep(long millis) throws InterruptedException;
  }

  private final HttpClient delegate;
  private final int retries;
  private final long maxWaitSeconds;
  private final Supplier<String> authorization;
  private final Sleeper sleeper;

  RetryingHttpClient(
      HttpClient delegate,
      int retries,
      long maxWaitSeconds,
      Supplier<String> authorization,
      Sleeper sleeper) {
    this.delegate = delegate;
    this.retries = retries;
    this.maxWaitSeconds = maxWaitSeconds;
    this.authorization = authorization;
    this.sleeper = sleeper;
  }

  /** The seconds a 429 says to wait (its Retry-After header), or empty. */
  public static OptionalLong retryAfterSeconds(HttpResponse<?> response) {
    if (response == null || response.statusCode() != 429) {
      return OptionalLong.empty();
    }
    String value = response.headers().firstValue("Retry-After").orElse("").trim();
    if (!value.matches("\\d{1,9}")) {
      return OptionalLong.empty();
    }
    return OptionalLong.of(Long.parseLong(value));
  }

  @Override
  public <T> HttpResponse<T> send(HttpRequest request, HttpResponse.BodyHandler<T> handler)
      throws IOException, InterruptedException {
    for (int attempt = 0; ; attempt++) {
      HttpResponse<T> response = delegate.send(request, handler);
      OptionalLong wait = retryAfterSeconds(response);
      if (!wait.isPresent() || attempt >= retries) {
        return response;
      }
      if (response.body() instanceof InputStream) {
        ((InputStream) response.body()).close();
      }
      sleeper.sleep(Math.min(wait.getAsLong(), maxWaitSeconds) * 1000);
      if (authorization != null && request.headers().firstValue("Authorization").isPresent()) {
        request = withAuthorization(request, authorization.get());
      }
    }
  }

  /** A copy of the request with another Authorization header (Java 11 has no
   * HttpRequest.newBuilder(request, filter)). */
  static HttpRequest withAuthorization(HttpRequest request, String value) {
    HttpRequest.Builder copy =
        HttpRequest.newBuilder(request.uri()).expectContinue(request.expectContinue());
    request.timeout().ifPresent(copy::timeout);
    request.version().ifPresent(copy::version);
    copy.method(
        request.method(), request.bodyPublisher().orElse(HttpRequest.BodyPublishers.noBody()));
    request
        .headers()
        .map()
        .forEach(
            (name, values) -> {
              if (!name.equalsIgnoreCase("Authorization")) {
                values.forEach(v -> copy.header(name, v));
              }
            });
    return copy.header("Authorization", value).build();
  }

  @Override
  public <T> CompletableFuture<HttpResponse<T>> sendAsync(
      HttpRequest request, HttpResponse.BodyHandler<T> handler) {
    return delegate.sendAsync(request, handler);
  }

  @Override
  public <T> CompletableFuture<HttpResponse<T>> sendAsync(
      HttpRequest request,
      HttpResponse.BodyHandler<T> handler,
      HttpResponse.PushPromiseHandler<T> pushPromiseHandler) {
    return delegate.sendAsync(request, handler, pushPromiseHandler);
  }

  @Override
  public Optional<CookieHandler> cookieHandler() {
    return delegate.cookieHandler();
  }

  @Override
  public Optional<Duration> connectTimeout() {
    return delegate.connectTimeout();
  }

  @Override
  public Redirect followRedirects() {
    return delegate.followRedirects();
  }

  @Override
  public Optional<ProxySelector> proxy() {
    return delegate.proxy();
  }

  @Override
  public SSLContext sslContext() {
    return delegate.sslContext();
  }

  @Override
  public SSLParameters sslParameters() {
    return delegate.sslParameters();
  }

  @Override
  public Optional<Authenticator> authenticator() {
    return delegate.authenticator();
  }

  @Override
  public Version version() {
    return delegate.version();
  }

  @Override
  public Optional<Executor> executor() {
    return delegate.executor();
  }

  /** An HttpClient.Builder whose clients retry like {@link RetryingHttpClient}. */
  static final class Builder implements HttpClient.Builder {
    private final HttpClient.Builder delegate;
    private final int retries;
    private final long maxWaitSeconds;
    private final Supplier<String> authorization;
    private final Sleeper sleeper;

    Builder(
        HttpClient.Builder delegate,
        int retries,
        long maxWaitSeconds,
        Supplier<String> authorization,
        Sleeper sleeper) {
      this.delegate = delegate;
      this.retries = retries;
      this.maxWaitSeconds = maxWaitSeconds;
      this.authorization = authorization;
      this.sleeper = sleeper;
    }

    @Override
    public HttpClient build() {
      return new RetryingHttpClient(
          delegate.build(), retries, maxWaitSeconds, authorization, sleeper);
    }

    @Override
    public HttpClient.Builder cookieHandler(CookieHandler cookieHandler) {
      delegate.cookieHandler(cookieHandler);
      return this;
    }

    @Override
    public HttpClient.Builder connectTimeout(Duration duration) {
      delegate.connectTimeout(duration);
      return this;
    }

    @Override
    public HttpClient.Builder sslContext(SSLContext sslContext) {
      delegate.sslContext(sslContext);
      return this;
    }

    @Override
    public HttpClient.Builder sslParameters(SSLParameters sslParameters) {
      delegate.sslParameters(sslParameters);
      return this;
    }

    @Override
    public HttpClient.Builder executor(Executor executor) {
      delegate.executor(executor);
      return this;
    }

    @Override
    public HttpClient.Builder followRedirects(Redirect policy) {
      delegate.followRedirects(policy);
      return this;
    }

    @Override
    public HttpClient.Builder version(Version version) {
      delegate.version(version);
      return this;
    }

    @Override
    public HttpClient.Builder priority(int priority) {
      delegate.priority(priority);
      return this;
    }

    @Override
    public HttpClient.Builder proxy(ProxySelector proxySelector) {
      delegate.proxy(proxySelector);
      return this;
    }

    @Override
    public HttpClient.Builder authenticator(Authenticator authenticator) {
      delegate.authenticator(authenticator);
      return this;
    }
  }
}
