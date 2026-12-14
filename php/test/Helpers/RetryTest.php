<?php

namespace Signedly\Test\Helpers;

use GuzzleHttp\Promise\Create;
use GuzzleHttp\Psr7\Response;
use PHPUnit\Framework\TestCase;
use Psr\Http\Message\RequestInterface;
use Signedly\Api\DocumentsApi;
use Signedly\ApiException;
use Signedly\Helpers\SignedlyAuth;

/**
 * client() sends a call refused with 429 and Retry-After again: after that many
 * seconds (at most 60), up to 3 times, with the token asked for again.
 */
class RetryTest extends TestCase
{
    /** @var array<int, array{0: string, 1: string, 2: string}> path, Authorization, body */
    private array $calls = [];
    /** @var array<int, int|null> the delay (ms) Guzzle was asked to wait before each call */
    private array $delays = [];
    private int $tokens = 0;

    /**
     * A handler answering /ap1/token/ with a new token each time (expiring at
     * once) and every other call with the next scripted [status, headers], then 200.
     */
    private function handler(array $script): callable
    {
        return function (RequestInterface $request, array $options) use (&$script) {
            $path = $request->getUri()->getPath();
            if ($path === '/ap1/token/') {
                $this->tokens += 1;
                return Create::promiseFor(new Response(200, ['Content-Type' => 'application/json'], json_encode([
                    'access_token' => 'tok-' . $this->tokens,
                    'expiry_date' => '2000-01-01T00:00:00Z',
                ])));
            }
            $this->calls[] = [$path, $request->getHeaderLine('Authorization'), (string) $request->getBody()];
            $this->delays[] = $options['delay'] ?? null;
            [$status, $headers] = array_shift($script) ?? [200, []];
            $body = $status === 200
                ? ($path === '/ap1/upload/'
                    ? ['id' => '1', 'name' => 't', 'type' => 2, 'status' => 2, 'is_test' => true]
                    : ['count' => 0, 'results' => []])
                : ['detail' => 'Request was throttled.'];
            return Create::promiseFor(new Response($status, $headers + ['Content-Type' => 'application/json'], json_encode($body)));
        };
    }

    private function documents(array $script, int $retries = SignedlyAuth::RETRIES): DocumentsApi
    {
        $auth = new SignedlyAuth('id', 'secret', 'http://signedly.test', $retries, SignedlyAuth::MAX_WAIT, $this->handler($script));
        return new DocumentsApi($auth->client(), $auth->config());
    }

    public function testA429WithRetryAfterIsSentAgainWithTheTokenAskedAgain(): void
    {
        $page = $this->documents([[429, ['Retry-After' => '7']]])->listDocuments();
        $this->assertSame(0, $page->getCount());
        $this->assertCount(2, $this->calls);
        $this->assertSame(7000, $this->delays[1]);
        $this->assertNotSame($this->calls[0][1], $this->calls[1][1]);
        $this->assertStringStartsWith('Bearer tok-', $this->calls[1][1]);
    }

    public function testThree429sThenTheFourthThrowsThe429(): void
    {
        try {
            $this->documents(array_fill(0, 4, [429, ['Retry-After' => '1']]))->listDocuments();
            $this->fail('no ApiException');
        } catch (ApiException $refused) {
            $this->assertSame(429, $refused->getCode());
        }
        $this->assertCount(4, $this->calls);
        $this->assertSame([1000, 1000, 1000], array_slice($this->delays, 1));
    }

    public function testALongRetryAfterWaitsAtMost60Seconds(): void
    {
        $this->documents([[429, ['Retry-After' => '3600']]])->listDocuments();
        $this->assertSame(60000, $this->delays[1]);
    }

    public function testA429WithoutAUsableRetryAfterThrowsAtOnce(): void
    {
        foreach ([[], ['Retry-After' => 'soon'], ['Retry-After' => '-1']] as $headers) {
            $this->calls = [];
            try {
                $this->documents([[429, $headers]])->listDocuments();
                $this->fail('no ApiException');
            } catch (ApiException $refused) {
                $this->assertSame(429, $refused->getCode());
            }
            $this->assertCount(1, $this->calls, json_encode($headers));
        }
    }

    public function testRetriesZeroTurnsItOff(): void
    {
        $this->expectException(ApiException::class);
        try {
            $this->documents([[429, ['Retry-After' => '1']]], 0)->listDocuments();
        } finally {
            $this->assertCount(1, $this->calls);
        }
    }

    public function testAnUploadRefusedWith429IsSentAgainWhole(): void
    {
        $file = tempnam(sys_get_temp_dir(), 'pdf');
        file_put_contents($file, '%PDF-1.4 retried');
        try {
            $this->documents([[429, ['Retry-After' => '0']]])->uploadDocument(new \SplFileObject($file), 't', 2);
        } finally {
            unlink($file);
        }
        $this->assertCount(2, $this->calls);
        foreach ($this->calls as [$path, , $body]) {
            $this->assertSame('/ap1/upload/', $path);
            $this->assertStringContainsString('%PDF-1.4 retried', $body);
        }
    }

    public function testRetryAfterSecondsReadsWholeSecondsFromA429Only(): void
    {
        $this->assertSame(12, SignedlyAuth::retryAfterSeconds(new Response(429, ['Retry-After' => '12'])));
        $this->assertSame(0, SignedlyAuth::retryAfterSeconds(new Response(429, ['Retry-After' => '0'])));
        $this->assertNull(SignedlyAuth::retryAfterSeconds(new Response(429)));
        $this->assertNull(SignedlyAuth::retryAfterSeconds(new Response(503, ['Retry-After' => '12'])));
        $this->assertNull(SignedlyAuth::retryAfterSeconds(null));
    }
}
