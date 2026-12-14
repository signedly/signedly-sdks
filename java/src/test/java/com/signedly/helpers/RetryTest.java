package com.signedly.helpers;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.signedly.api.DocumentsApi;
import com.signedly.client.ApiClient;
import com.signedly.client.ApiException;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

/**
 * A 429 with Retry-After is sent again after that wait (at most maxWait), up to the
 * retry count; a 429 without Retry-After (this month's test documents used up) fails at
 * once; retries 0 turns it off; an upload is sent again whole, with a fresh token.
 */
class RetryTest {
  private static final String EMPTY_LIST =
      "{\"count\": 0, \"next\": null, \"previous\": null, \"results\": []}";
  private final List<String> seen = new ArrayList<>();
  private final List<Long> slept = new ArrayList<>();
  private HttpServer server;

  private static void answer(HttpExchange exchange, int status, String body, String retryAfter)
      throws IOException {
    byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
    exchange.getResponseHeaders().add("Content-Type", "application/json");
    if (retryAfter != null) {
      exchange.getResponseHeaders().add("Retry-After", retryAfter);
    }
    exchange.sendResponseHeaders(status, bytes.length);
    exchange.getResponseBody().write(bytes);
    exchange.close();
  }

  /** A server whose /documents/ and /upload/ answer 429 `busy` times first. */
  private ApiClient busy(int busyTimes, String retryAfter, int retries, long maxWait)
      throws IOException {
    int[] left = {busyTimes, busyTimes};
    int[] issued = {0};
    server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext(
        "/ap1/token/",
        exchange -> {
          issued[0] += 1;
          seen.add("token");
          OffsetDateTime now = OffsetDateTime.now();
          answer(
              exchange,
              200,
              "{\"access_token\": \"tok-"
                  + issued[0]
                  + "\", \"refresh_token\": \"ref-1\", \"expiry_date\": \""
                  + now.plusHours(2)
                  + "\", \"refresh_token_expiry_date\": \""
                  + now.plusDays(7)
                  + "\"}",
              null);
        });
    server.createContext(
        "/ap1/documents/",
        exchange -> {
          seen.add("documents " + exchange.getRequestHeaders().getFirst("Authorization"));
          if (left[0]-- > 0) {
            answer(exchange, 429, "{\"detail\": \"Request was throttled.\"}", retryAfter);
          } else {
            answer(exchange, 200, EMPTY_LIST, null);
          }
        });
    server.createContext(
        "/ap1/upload/",
        exchange -> {
          String body =
              new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.ISO_8859_1);
          seen.add("upload " + body.contains("%PDF-1.4 test"));
          if (left[1]-- > 0) {
            answer(exchange, 429, "{\"detail\": \"Request was throttled.\"}", retryAfter);
          } else {
            answer(
                exchange,
                200,
                "{\"id\": \"00000000-0000-0000-0000-000000000001\", \"is_test\": true}",
                null);
          }
        });
    server.start();
    String host = "http://127.0.0.1:" + server.getAddress().getPort();
    return SignedlyAuth.client("id", "secret", host, retries, maxWait, slept::add);
  }

  @AfterEach
  void stop() {
    if (server != null) {
      server.stop(0);
    }
  }

  @Test
  void busyIsSentAgainAfterRetryAfter() throws Exception {
    DocumentsApi documents = new DocumentsApi(busy(1, "2", 3, 60));
    assertEquals(0, documents.listDocuments(null, null, null, null, null).getCount());
    assertEquals(
        List.of("token", "documents Bearer tok-1", "documents Bearer tok-1"), seen);
    assertEquals(List.of(2000L), slept);
  }

  @Test
  void givesUpAfterTheRetriesWithTheLast429() throws IOException {
    DocumentsApi documents = new DocumentsApi(busy(9, "1", 3, 60));
    ApiException refused =
        assertThrows(
            ApiException.class, () -> documents.listDocuments(null, null, null, null, null));
    assertEquals(429, refused.getCode());
    assertEquals(List.of(1000L, 1000L, 1000L), slept);
    assertEquals(5, seen.size()); // token + 4 tries
  }

  @Test
  void waitIsCappedAtMaxWait() throws Exception {
    DocumentsApi documents = new DocumentsApi(busy(1, "3600", 3, 60));
    documents.listDocuments(null, null, null, null, null);
    assertEquals(List.of(60000L), slept);
  }

  @Test
  void without429RetryAfterItFailsAtOnce() throws IOException {
    DocumentsApi documents = new DocumentsApi(busy(1, null, 3, 60));
    ApiException refused =
        assertThrows(
            ApiException.class, () -> documents.listDocuments(null, null, null, null, null));
    assertEquals(429, refused.getCode());
    assertTrue(slept.isEmpty());
  }

  @Test
  void zeroRetriesTurnsItOff() throws IOException {
    DocumentsApi documents = new DocumentsApi(busy(1, "1", 0, 60));
    ApiException refused =
        assertThrows(
            ApiException.class, () -> documents.listDocuments(null, null, null, null, null));
    assertEquals(429, refused.getCode());
    assertTrue(slept.isEmpty());
  }

  @Test
  void uploadIsSentAgainWhole() throws Exception {
    DocumentsApi documents = new DocumentsApi(busy(1, "1", 3, 60));
    Path pdf = Files.createTempFile("t", ".pdf");
    Files.write(pdf, "%PDF-1.4 test".getBytes(StandardCharsets.ISO_8859_1));
    assertEquals(true, documents.uploadDocument(pdf.toFile(), "t", 2, null).getIsTest());
    assertEquals(List.of("token", "upload true", "upload true"), seen);
  }
}
