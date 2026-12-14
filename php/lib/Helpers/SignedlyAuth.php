<?php
/**
 * Hand-written helper, kept when the SDK is regenerated (.openapi-generator-ignore).
 *
 *   $auth = new \Signedly\Helpers\SignedlyAuth($clientId, $clientSecret); // test keys too
 *   $documents = (new \Signedly\Api\DocumentsApi($auth->client(), $auth->config()))->listDocuments();
 *
 * config() fetches the access token the first time and renews it (refresh token,
 * then the keys again) shortly before it expires; call it again for long jobs.
 *
 * client() is a Guzzle client that sends a call refused with 429 and a Retry-After
 * header (too many calls this minute) again after that many seconds (at most 60),
 * up to 3 times; then it throws ApiException with the last 429. A 429 without
 * Retry-After (this month's test documents are used up) throws at once. A refused
 * call did nothing, so sending it again is safe, uploads and sends included.
 * new SignedlyAuth($id, $secret, $host, 0) turns this off.
 */

namespace Signedly\Helpers;

use GuzzleHttp\Client;
use GuzzleHttp\ClientInterface;
use GuzzleHttp\Exception\RequestException;
use GuzzleHttp\HandlerStack;
use GuzzleHttp\Middleware;
use Psr\Http\Message\RequestInterface;
use Psr\Http\Message\ResponseInterface;
use Signedly\Api\AuthenticationApi;
use Signedly\Configuration;
use Signedly\ApiException;
use Signedly\Model\GetAccessTokenRequest;
use Signedly\Model\RefreshAccessTokenRequest;

class SignedlyAuth
{
    public const LIVE_HOST = 'https://l0ads.signedly.com';
    private const RENEW_BEFORE = 120;
    public const RETRIES = 3;
    public const MAX_WAIT = 60;

    private string $clientId;
    private string $clientSecret;
    private Configuration $config;
    private AuthenticationApi $auth;
    private string $refreshToken = '';
    private int $expires = 0;
    private int $refreshExpires = 0;
    private int $retries;
    private int $maxWait;
    /** @var callable|null */
    private $handler;
    private ?ClientInterface $client = null;

    /**
     * @param callable|null $handler a Guzzle handler (tests pass a MockHandler)
     */
    public function __construct(
        string $clientId,
        string $clientSecret,
        string $host = self::LIVE_HOST,
        int $retries = self::RETRIES,
        int $maxWait = self::MAX_WAIT,
        ?callable $handler = null
    ) {
        $this->clientId = $clientId;
        $this->clientSecret = $clientSecret;
        $this->retries = $retries;
        $this->maxWait = $maxWait;
        $this->handler = $handler;
        $this->config = (new Configuration())->setHost($host);
        $this->auth = new AuthenticationApi($this->client(), (new Configuration())->setHost($host));
    }

    /** The seconds a 429 says to wait (its Retry-After header), or null. */
    public static function retryAfterSeconds(?ResponseInterface $response): ?int
    {
        if ($response === null || $response->getStatusCode() !== 429) {
            return null;
        }
        $value = trim($response->getHeaderLine('Retry-After'));
        return preg_match('/^\d+$/', $value) ? (int) $value : null;
    }

    /**
     * A Guzzle client for the generated API classes: it sends a call refused with
     * 429 and Retry-After again (see the top of this file).
     */
    public function client(): ClientInterface
    {
        if ($this->client !== null) {
            return $this->client;
        }
        $stack = HandlerStack::create($this->handler);
        $retries = $this->retries;
        $maxWait = $this->maxWait;
        $decide = static function (
            int $tries,
            RequestInterface $request,
            ?ResponseInterface $response = null,
            $error = null
        ) use ($retries): bool {
            if ($response === null && $error instanceof RequestException) {
                $response = $error->getResponse();
            }
            return $tries < $retries
                && self::retryAfterSeconds($response) !== null
                && $request->getBody()->isSeekable();
        };
        $delay = static function (int $tries, ?ResponseInterface $response = null) use ($maxWait): int {
            return min((int) self::retryAfterSeconds($response), $maxWait) * 1000;
        };
        // Inside http_errors, so the retry sees the 429 itself.
        $stack->after('http_errors', Middleware::retry($decide, $delay), 'signedly_retry');
        // Each new try asks for the token again: the waits can outlast it.
        $stack->after('signedly_retry', function (callable $next) {
            return function (RequestInterface $request, array $options) use ($next) {
                if (($options['retries'] ?? 0) > 0 && $request->hasHeader('Authorization')) {
                    $config = $this->config();
                    $request = $request->withHeader(
                        'Authorization',
                        $config->getApiKeyPrefix('Authorization') . ' ' . $config->getApiKey('Authorization')
                    );
                }
                return $next($request, $options);
            };
        }, 'signedly_token');
        $this->client = new Client(['handler' => $stack]);
        return $this->client;
    }

    public function config(): Configuration
    {
        $now = time();
        if ($now < $this->expires - self::RENEW_BEFORE) {
            return $this->config;
        }
        $token = null;
        if ($this->refreshToken !== '' && $now < $this->refreshExpires - self::RENEW_BEFORE) {
            try {
                $token = $this->auth->refreshAccessToken(
                    new RefreshAccessTokenRequest(['refresh_token' => $this->refreshToken])
                );
            } catch (ApiException $refused) {
                // A refused refresh token (signed out, or replaced) isn't fatal:
                // log in again with the keys.
                $this->refreshToken = '';
            }
        }
        if ($token === null) {
            $token = $this->auth->getAccessToken(new GetAccessTokenRequest([
                'client_id' => $this->clientId,
                'client_secret' => $this->clientSecret,
            ]));
        }
        $this->refreshToken = $token->getRefreshToken() ?: $this->refreshToken;
        $this->expires = $token->getExpiryDate() ? $token->getExpiryDate()->getTimestamp() : 0;
        if ($token->getRefreshTokenExpiryDate()) {
            $this->refreshExpires = $token->getRefreshTokenExpiryDate()->getTimestamp();
        }
        $this->config->setApiKey('Authorization', $token->getAccessToken());
        $this->config->setApiKeyPrefix('Authorization', 'Bearer');
        return $this->config;
    }
}
