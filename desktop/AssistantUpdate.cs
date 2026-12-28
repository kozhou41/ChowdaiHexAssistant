using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Cache;
using System.Reflection;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

// Inspect does no installation. A managed desktop can stage an offer once it is safe to restart.
internal static class AssistantUpdate {
    const string Repository = "yuejianli-z/Hextech-ARAM-Cheat-Sheet";
    const string RawManifest = "https://raw.githubusercontent.com/" + Repository + "/main/assistant-latest.json";
    // Same official file and revision. A different Raw path can recover a stale edge error.
    const string RawBranchManifest = "https://raw.githubusercontent.com/" + Repository + "/refs/heads/main/assistant-latest.json";
    const string ApiManifest = "https://api.github.com/repos/" + Repository + "/contents/assistant-latest.json?ref=main";
    static long apiRetryTicks;
    sealed class ApiCooldown : Exception { }
    internal static bool IsLimited(HttpWebResponse response) {
        return (int)response.StatusCode == 429 || (response.StatusCode == HttpStatusCode.Forbidden &&
            (response.Headers["X-RateLimit-Remaining"] == "0" || !String.IsNullOrEmpty(response.Headers["Retry-After"])));
    }
    // The desktop can still reach Raw while the API quota is exhausted.
    static Version RequestBackup(Func<Uri, Version> request) {
        if (DateTime.UtcNow.Ticks < System.Threading.Interlocked.Read(ref apiRetryTicks))
            throw new ApiCooldown();
        try { return request(new Uri(ApiManifest)); }
        catch (WebException error) {
            var response = error.Response as HttpWebResponse;
            if (response != null && IsLimited(response)) {
                var now = DateTime.UtcNow;
                var until = now.AddMinutes(1);
                long seconds;
                if (Int64.TryParse(response.Headers["Retry-After"], out seconds) && seconds >= 60)
                    until = now.AddSeconds(Math.Min(3660, (double)seconds + 1));
                if (response.Headers["X-RateLimit-Remaining"] == "0" &&
                    Int64.TryParse(response.Headers["X-RateLimit-Reset"], out seconds)) {
                    var epoch = new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc);
                    double wait = seconds - (now - epoch).TotalSeconds + 1;
                    if (wait > (until - now).TotalSeconds) until = now.AddSeconds(Math.Min(3660, wait));
                }
                System.Threading.Interlocked.Exchange(ref apiRetryTicks, until.Ticks);
            }
            throw;
        }
    }

    [DataContract]
    sealed class Release {
        // A string member silently coerces numeric JSON on .NET Framework.
        [DataMember(Name="version", IsRequired=true)] public object Version;
        [DataMember(Name="sha256")] public object Digest;
        internal static readonly object Missing = new object();
        [OnDeserializing] void Init(StreamingContext context) { Digest = Missing; }
    }

    // The Framework reader accepts EOF after the version, even with a missing
    // closing brace. Verify one complete envelope before comparing any version.
    static void CheckEnvelope(string json) {
        string document = json.Trim(' ', '\t', '\n', '\r');
        if (document.Length < 2 || document[0] != '{') throw new InvalidDataException();
        int depth = 0;
        bool quoted = false;
        char last = '\0';
        for (int i = 0; i < document.Length; ++i) {
            char c = document[i];
            if (quoted) {
                if (c == '\\') ++i;
                else if (c == '"') quoted = false;
                else if (c < ' ') throw new InvalidDataException();
                continue;
            }
            if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
            if (c == '"') quoted = true;
            if (c == '{' || c == '[') ++depth;
            if (c == '}' || c == ']') {
                if (last == ',' || (--depth == 0 && i != document.Length - 1))
                    throw new InvalidDataException();
            }
            last = c;
        }
        if (quoted || depth != 0 || last != '}') throw new InvalidDataException();
    }

    const int limit = 16384;
    internal sealed class Published {
        internal readonly Version Number;
        internal readonly string Digest;
        internal Published(Version number, string digest) { Number = number; Digest = digest; }
    }
    internal static Version ReadVersion(Stream body) { return ReadResponseVersion(body, -1); }
    internal static Version ReadResponseVersion(Stream body, long declared) {
        return ReadManifest(body, declared).Number;
    }
    internal static Published ReadManifest(Stream body, long declared) {
        if (declared > limit) throw new InvalidDataException();
        var bytes = new byte[limit + 1];
        int count = 0, n;
        while (count <= limit && (n = body.Read(bytes, count, bytes.Length - count)) != 0)
            count += n;
        if (count > limit) throw new InvalidDataException();
        if (declared >= 0 && count != declared) throw new IOException("Incomplete version response");
        int offset = count >= 3 && bytes[0] == 0xef && bytes[1] == 0xbb && bytes[2] == 0xbf ? 3 : 0;
        CheckEnvelope(new UTF8Encoding(false,true).GetString(bytes, offset, count-offset));
        using (var data = new MemoryStream(bytes, offset, count-offset)) {
            var release = (Release)new DataContractJsonSerializer(typeof(Release)).ReadObject(data);
            Version version;
            string label = release == null ? null : release.Version as string;
            if (label == null || !Version.TryParse(label, out version) ||
                version.Build < 0 || version.Revision >= 0 || version.ToString() != label)
                throw new InvalidDataException();
            var digest = release.Digest as string;
            if (release.Digest != Release.Missing && (digest == null || digest.Length != 64 ||
                !System.Text.RegularExpressions.Regex.IsMatch(digest, @"\A[0-9a-fA-F]{64}\z")))
                throw new InvalidDataException();
            return new Published(version,digest);
        }
    }

    static Version RequestVersion(Uri address) {
        return RequestManifest(address,CancellationToken.None).Number;
    }
    // No proxy credentials, signed URLs, header contents or response bodies in the log.
    sealed class ManifestTrace {
        internal readonly Stopwatch Clock = Stopwatch.StartNew();
        internal volatile string Stage = "queued", Route = "unknown";
        internal volatile int Headers = -1, Routed = -1, Remaining = -1;
        internal string Details(Uri endpoint) {
            return " {stage=" + Stage + ",path=" + (endpoint.AbsoluteUri == RawBranchManifest ? "branch" :
                endpoint.AbsoluteUri == RawManifest ? "main" : endpoint.AbsoluteUri == ApiManifest ? "contents" : "custom") +
                ",proxy=" + Route + ",routeMs=" + Routed + ",headers=" + Headers +
                (Remaining < 0 ? "" : ",quota=" + Remaining) + "}";
        }
    }
    static Published RequestManifest(Uri address, CancellationToken cancel) {
        return ReadEndpoint(address,cancel,5000,new ManifestTrace());
    }
    static Published ReadEndpoint(Uri address, CancellationToken cancel, int timeout, ManifestTrace trace) {
        cancel.ThrowIfCancellationRequested();
        var request = (HttpWebRequest)WebRequest.Create(address);
        request.Timeout = request.ReadWriteTimeout = timeout;
        request.AllowAutoRedirect = false;
        request.CachePolicy = new System.Net.Cache.RequestCachePolicy(System.Net.Cache.RequestCacheLevel.NoCacheNoStore);
        request.UserAgent = "HextechAssistant-UpdateCheck";
        if (address.AbsoluteUri == ApiManifest) request.Accept = "application/vnd.github.raw+json";
        // ReadWriteTimeout only applies to a single read. Slow drips or a blocked
        // proxy lookup must not hold the button or delay the second endpoint.
        var call = Task.Run(delegate {
            trace.Stage = "proxy";
            // Use the request's own resolved service point. Do not make a separate PAC lookup.
            var route = request.ServicePoint.Address;
            trace.Route = route.Host == request.RequestUri.Host ? "target" :
                route.IsLoopback ? "local:" + route.Port : "system:" + route.Port;
            trace.Routed = (int)trace.Clock.ElapsedMilliseconds;
            trace.Stage = "headers";
            using (var response = (HttpWebResponse)request.GetResponse()) {
                trace.Headers = (int)trace.Clock.ElapsedMilliseconds;
                trace.Stage = "body";
                if (response.StatusCode != HttpStatusCode.OK)
                    throw new InvalidDataException();
                using (var stream = response.GetResponseStream()) {
                    var result = ReadManifest(stream, response.ContentLength);
                    trace.Stage = "validated";
                    return result;
                }
            }
        });
        try {
            if (Task.WaitAny(new Task[]{call}, timeout, cancel) < 0)
                throw new WebException("Version check timed out", WebExceptionStatus.Timeout);
        } catch {
            call.ContinueWith(t => {
                var late = t.Exception.GetBaseException() as WebException;
                if (late != null && late.Response != null) late.Response.Close();
            }, TaskContinuationOptions.OnlyOnFaulted);
            System.Threading.ThreadPool.QueueUserWorkItem(delegate { request.Abort(); });
            throw;
        }
        return call.GetAwaiter().GetResult();
    }

    // Raw GitHub and the Contents API serve the same branch and file. Only
    // recover transport failures, never accept a redirect or reinterpret bad JSON.
    internal static Version FetchVersion(Uri address, Func<Uri, Version> request) {
        if (address.Scheme != Uri.UriSchemeHttps || address.UserInfo.Length > 0) throw new InvalidDataException();
        if (address.AbsoluteUri != RawManifest) return request(address);
        try { return request(address); }
        catch (WebException error) {
            var http = error.Response as HttpWebResponse;
            if (http != null && http.StatusCode != HttpStatusCode.RequestTimeout &&
                (int)http.StatusCode < 500) throw;
            if (error.Response != null) error.Response.Close();
        }
        catch (IOException) { /* connection interrupted while reading the body */ }
        return RequestBackup(request);
    }

    static Version PublishedVersion() { Published unused; return ReadPublishedVersion(null,out unused); }

    static void EnsureTls() {
        // The standalone .NET Framework launcher can inherit only SSL 3 / TLS 1.0.
        // Keep OS negotiation (0) and modern protocol sets unchanged.
        var protocols = ServicePointManager.SecurityProtocol;
        const SecurityProtocolType legacy = SecurityProtocolType.Ssl3 | SecurityProtocolType.Tls | SecurityProtocolType.Tls11;
        if (protocols != 0 && (protocols & ~legacy) == 0)
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
    }

    // Pin the version the player saw. Never accept a digest from another
    // manifest, a custom check endpoint or a version-only legacy manifest.
    internal static string UpgradeDigest(Version expected, Func<Uri,Published> read) {
        Published release = null;
        FetchVersion(new Uri(RawManifest), delegate(Uri endpoint) {
            release = read(endpoint);
            return release.Number;
        });
        if (release.Number != expected)
            throw new InvalidDataException("发布版本已变化，请重新检查更新。");
        if (String.IsNullOrEmpty(release.Digest))
            throw new InvalidDataException("发布清单缺少校验值，请稍后重试。");
        return release.Digest;
    }

    internal static string StageUpgrade(Version expected, string directory, Action<int> progress, CancellationToken cancel) {
        string digest;
        return StageUpgrade(expected,directory,progress,cancel,out digest,null,null);
    }
    internal static string StageUpgrade(Version expected, string directory, Action<int> progress,
                                        CancellationToken cancel, out string digest, Result offer = null, Action<string> log = null) {
        digest = null;
        cancel.ThrowIfCancellationRequested();
        if (expected == null || expected.Build < 0 || expected.Revision >= 0)
            throw new InvalidDataException("更新版本无效。");
        EnsureTls();
        string pinned = offer == null ? null : offer.TakePin(expected);
        if (pinned == null) {
            try {
                pinned = UpgradeDigest(expected, uri => Recheck(uri,cancel,log));
            }
            catch (WebException error) { throw new UpdateFailure(Failure(error)); }
            catch (ApiCooldown error) { throw new UpdateFailure(Failure(error)); }
        } else if (log != null) log("update manifest verified in this check");
        string path = PackageDownload.Stage(expected,pinned,directory,progress,cancel,log);
        digest = pinned;
        return path;
    }

    internal sealed class UpdateFailure : IOException {
        internal UpdateFailure(string message) : base(message) {}
    }

    internal static bool Transient(WebException error) {
        var response = error.Response as HttpWebResponse;
        if (response != null) {
            string after = response.Headers["Retry-After"];
            if (!String.IsNullOrEmpty(after) && after != "0") return false;
            int code = (int)response.StatusCode;
            return code == 408 || code == 500 || code == 502 || code == 503 || code == 504;
        }
        switch (error.Status) {
            case WebExceptionStatus.SendFailure:
            case WebExceptionStatus.ConnectFailure:
            case WebExceptionStatus.ConnectionClosed:
            case WebExceptionStatus.ReceiveFailure:
            case WebExceptionStatus.KeepAliveFailure:
            case WebExceptionStatus.Timeout: return true;
            default: return false;
        }
    }

    internal static string ResponseStatus(WebException e) {
        var http = e.Response as HttpWebResponse;
        return http == null ? e.Status.ToString() : "HTTP" + (int)http.StatusCode;
    }

    static Published Attempt(Uri uri, CancellationToken cancel, Action<string> log, bool recheck) {
        var trace = new ManifestTrace();
        string status = "OK";
        try {
            return ReadEndpoint(uri, cancel, uri.AbsoluteUri == RawBranchManifest ? 10000 : 5000, trace);
        }
        catch (WebException e) {
            status = ResponseStatus(e);
            var response = e.Response as HttpWebResponse;
            if (response != null) {
                trace.Headers = (int)trace.Clock.ElapsedMilliseconds;
                trace.Stage = "http";
                int quota;
                if (int.TryParse(response.Headers["X-RateLimit-Remaining"],out quota)) trace.Remaining = quota;
            }
            throw;
        }
        catch (Exception e) { status = e.GetType().Name; throw; }
        finally {
            if (log != null) {
                string kind = uri.AbsoluteUri == ApiManifest ? "api" :
                    uri.AbsoluteUri == RawManifest || uri.AbsoluteUri == RawBranchManifest ? "raw" : "custom";
                string label = recheck ? "update manifest "+uri.Host+" "+status+" " : kind+"="+status+"/";
                log(label + trace.Clock.ElapsedMilliseconds + "ms" + trace.Details(uri));
            }
        }
    }

    // A late manual retry needs a new pin. Try Raw's explicit branch before falling back to Contents.
    static Published Recheck(Uri uri, CancellationToken cancel, Action<string> log) {
        try { return Attempt(uri,cancel,log,true); }
        catch (WebException e) {
            if (uri.AbsoluteUri != RawManifest || !Transient(e)) throw;
            if (e.Response != null) e.Response.Close();
        }
        if (cancel.WaitHandle.WaitOne(1000)) cancel.ThrowIfCancellationRequested();
        return Attempt(new Uri(RawBranchManifest),cancel,log,true);
    }

    static Version ReadPublishedVersion(Action<string> record, out Published trusted) {
        trusted = null;
        using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Rune.assistant.update")) {
            if (source == null) return null;
            Uri address;
            using (var reader = new StreamReader(source)) address = new Uri(reader.ReadToEnd());
            EnsureTls();
            Published verified = null;
            bool retryRaw = false, limited = false;
            Func<Uri, Version> read = delegate(Uri endpoint) {
                try {
                    var manifest = Attempt(endpoint,CancellationToken.None,record,false);
                    if (address.AbsoluteUri == RawManifest && (endpoint.AbsoluteUri == RawManifest ||
                        endpoint.AbsoluteUri == ApiManifest || endpoint.AbsoluteUri == RawBranchManifest))
                        verified = manifest;
                    return manifest.Number;
                } catch (WebException e) {
                    if (endpoint.AbsoluteUri == RawManifest) retryRaw = Transient(e);
                    throw;
                } catch (IOException) {
                    if (endpoint.AbsoluteUri == RawManifest) retryRaw = true;
                    throw;
                }
            };
            try {
                Version result = FetchVersion(address,read);
                trusted = verified;
                return result;
            }
            catch (ApiCooldown) { if (!retryRaw) throw; limited = true; }
            catch (WebException e) {
                var http = e.Response as HttpWebResponse;
                limited = http != null && IsLimited(http);
                if (!retryRaw || (!limited && !Transient(e))) throw;
                if (http != null) http.Close();
            }
            catch (IOException) { if (!retryRaw) throw; }
            // One bounded retry, never replay a rate-limited Contents request.
            if (record != null) record("retry=raw delay=1000ms");
            Thread.Sleep(1000);
            try {
                Version result = read(new Uri(RawBranchManifest));
                trusted = verified;
                return result;
            }
            catch (WebException e) {
                if (!limited || !Transient(e)) throw;
                if (e.Response != null) e.Response.Close();
                throw new ApiCooldown();
            }
        }
    }

    internal sealed class Result {
        internal readonly string Message;
        // Set only if the published release is newer than both local copies.
        internal readonly Version Available;
        internal readonly bool Failed;
        // One offer, one immediate staging attempt. No disk cache or global last-known hash.
        Published pin;
        Stopwatch age;
        internal void Remember(Published manifest) {
            if (manifest != null && manifest.Number == Available && !String.IsNullOrEmpty(manifest.Digest)) {
                pin = manifest;
                age = Stopwatch.StartNew();
            }
        }
        internal string TakePin(Version version) {
            var value = Interlocked.Exchange(ref pin,null);
            if (value == null || value.Number != version || age.ElapsedMilliseconds >= 60000) return null;
            return value.Digest;
        }
        internal Result(string message, Version available = null, bool failed = false) {
            Message = message;
            Available = available;
            Failed = failed;
        }
    }

    internal static Result Compare(Version current, Version linked, Version published) {
        if (published != null && published > current && (linked == null || published > linked))
            return new Result("发现新版 " + published, published);
        if (linked != null && linked > current)
            return new Result("本机已有新版 " + linked + "，退出后从开始菜单重新打开");
        if (published == null) return new Result("当前版本 " + current + "  ·  暂未开通在线更新");
        return new Result(current == published ? current + " 已是最新版" : "当前版本 " + current + " 高于发布版 " + published);
    }

    internal static string Describe(Version current, Version linked, Version published) {
        return Compare(current, linked, published).Message;
    }

    internal static string Failure(Exception error) {
        if (error is ApiCooldown) return "GitHub 备用接口仍在限流，请稍后重试";
        var web = error as WebException;
        if (web != null) {
            using (var response = web.Response as HttpWebResponse) {
                if (response != null) {
                    if (response.StatusCode == HttpStatusCode.ProxyAuthenticationRequired)
                        return "代理要求身份验证，请检查系统代理";
                    if (IsLimited(response))
                        return "GitHub 请求次数已达上限，请稍后重试";
                    return "读取版本清单失败（HTTP " + (int)response.StatusCode + "）";
                }
            }
            if (web.Status == WebExceptionStatus.Timeout) return "检查超时，请稍后重试";
            if (web.Status == WebExceptionStatus.SecureChannelFailure || web.Status == WebExceptionStatus.TrustFailure)
                return "GitHub 安全连接失败";
            if (web.Status == WebExceptionStatus.NameResolutionFailure) return "无法解析 GitHub 地址，请检查网络";
            if (web.Status == WebExceptionStatus.ProxyNameResolutionFailure) return "无法解析代理地址，请检查系统代理";
            return "无法连接 GitHub\n请检查网络";
        }
        if (error is InvalidDataException || error is SerializationException ||
            error is DecoderFallbackException || error is System.Xml.XmlException) return "版本清单格式错误";
        if (error is IOException) return "连接中断，请稍后重试";
        return "检查失败，请稍后重试";
    }

    internal static Result Unavailable(Version current, Version linked, Exception error) {
        string failure = Failure(error); // Also disposes any HTTP error response.
        if (linked != null && linked > current) failure = "本机已绑定 " + linked + "\n" + failure;
        return new Result(failure, null, true);
    }
    internal static Result Inspect(string label) { return InspectWithLog(label, null); }
    internal static Result InspectWithLog(string label, Action<string> record) {
        Version current;
        if (!Version.TryParse(label, out current)) return new Result("预览版暂不支持检查更新");
        Version linked = null;
        try { linked = LeagueAutoStart.LinkedVersion(); }
        catch (Exception) { /* A missing or inaccessible linkage must not prevent online checks. */ }
        try {
            Published trusted;
            var result = Compare(current, linked, ReadPublishedVersion(record,out trusted));
            result.Remember(trusted);
            return result;
        }
        catch (Exception error) { return Unavailable(current, linked, error); }
    }

    internal static string Check(string label) { return Inspect(label).Message; }
}

// Offline-testable staging only. The caller owns a private, empty directory,
// schedules this synchronous method off the UI thread and promotes on success.
internal static partial class PackageDownload {
    const string Releases = "https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/releases/download/v";
    const long MaxBytes = 512L * 1024 * 1024;
    const int MaxRedirects = 3;
    const int BufferSize = 65536;

    internal static string Stage(Version expected, string sha256, string directory, Action<int> progress, CancellationToken cancel, Action<string> log = null) {
        return StageCore(expected, sha256, directory, progress, cancel, Fetch, log);
    }

    sealed class Reply : IDisposable {
        internal int Status;
        internal string Location, Encoding, Range;
        internal long Length;
        internal Stream Body;
        internal HttpWebResponse Response;
        internal CancellationTokenRegistration Abort;
        public void Dispose() {
            try { if (Body != null) Body.Dispose(); }
            finally {
                try { if (Response != null) Response.Close(); }
                finally { Abort.Dispose(); }
            }
        }
    }

    static HttpWebRequest Request(Uri uri) {
        var req = (HttpWebRequest)WebRequest.Create(uri);
        req.Method = "GET";
        req.AllowAutoRedirect = false;
        req.AutomaticDecompression = DecompressionMethods.None;
        req.CachePolicy = new RequestCachePolicy(RequestCacheLevel.NoCacheNoStore);
        req.UserAgent = "HextechAssistant-Update";
        req.Accept = "application/octet-stream";
        req.Timeout = req.ReadWriteTimeout = 30000;
        req.KeepAlive = false;
        return req;
    }

    static Reply Fetch(Uri uri, CancellationToken token) {
        var req = Request(uri);
        var reply = new Reply();
        try {
            reply.Abort = token.Register(delegate {
                ThreadPool.QueueUserWorkItem(delegate { req.Abort(); });
            });
            token.ThrowIfCancellationRequested();
            var response = reply.Response = (HttpWebResponse)req.GetResponse();
            reply.Status = (int)response.StatusCode;
            reply.Location = response.Headers[HttpResponseHeader.Location];
            reply.Length = response.ContentLength;
            reply.Encoding = response.ContentEncoding;
            reply.Range = response.Headers[HttpResponseHeader.ContentRange];
            if (reply.Status == 200) reply.Body = response.GetResponseStream();
            return reply;
        } catch {
            reply.Dispose();
            throw;
        }
    }

    static Uri Redirect(string location) {
        Uri next;
        // Check the raw authority too. Reject ambiguous slashes, userinfo,
        // port changes, trailing dots and encoded or lookalike host names.
        if (String.IsNullOrEmpty(location) || location.IndexOf('\\') >= 0 ||
            location.IndexOf('#') >= 0 || !Uri.TryCreate(location, UriKind.Absolute, out next) ||
            next.Scheme != Uri.UriSchemeHttps || next.UserInfo.Length != 0 || next.Port != 443 ||
            (next.Host != "release-assets.githubusercontent.com" && next.Host != "objects.githubusercontent.com") ||
            !location.StartsWith("https://" + next.Host + "/", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("更新下载地址无效。");
        return next;
    }

    static void Copy(Reply reply, Stream file, string digest, Action<int> progress, CancellationToken token) {
        long declared = reply.Length, total = 0;
        if (reply.Body == null || declared == 0 || declared < -1 || declared > MaxBytes ||
            !String.IsNullOrEmpty(reply.Range) || (!String.IsNullOrEmpty(reply.Encoding) &&
            !String.Equals(reply.Encoding, "identity", StringComparison.OrdinalIgnoreCase)))
            throw new InvalidDataException("更新文件长度或格式无效。");
        int last = 0;
        var buffer = new byte[BufferSize];
        using (var hash = SHA256.Create()) {
            for (;;) {
                token.ThrowIfCancellationRequested();
                int count = reply.Body.Read(buffer, 0, buffer.Length);
                token.ThrowIfCancellationRequested();
                if (count == 0) break;
                total += count;
                if (total > MaxBytes || (declared > 0 && total > declared))
                    throw new InvalidDataException("更新文件过大或响应长度错误。");
                file.Write(buffer, 0, count);
                hash.TransformBlock(buffer, 0, count, null, 0);
                if (progress != null && declared > 0) {
                    int percent = Math.Min(99, (int)(total * 100 / declared));
                    if (percent > last) progress(last = percent);
                }
            }
            if (total == 0 || (declared > 0 && total != declared))
                throw new InvalidDataException("更新文件不完整。");
            hash.TransformFinalBlock(buffer, 0, 0);
            string actual = BitConverter.ToString(hash.Hash).Replace("-", "");
            if (!String.Equals(actual, digest, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("更新文件校验失败。");
        }
    }

    static void CheckVersion(string path, string version) {
        var info = FileVersionInfo.GetVersionInfo(path);
        if ((info.ProductName != "周大海斗助手" && info.ProductName != "海斗小抄") || info.ProductVersion != version || info.FileVersion != version + ".0")
            throw new InvalidDataException("下载的程序或版本不匹配。");
    }

    // The release endpoint and its allowlisted redirects share a retry budget.
    // Never log the signed redirect URL. No blind restart after writing any bytes.
    static Reply OpenWithRetry(Uri uri, CancellationToken token,
            Func<Uri,CancellationToken,Reply> fetch, ref int remaining, Action<string> log = null) {
        for (;;) {
            token.ThrowIfCancellationRequested();
            var clock = Stopwatch.StartNew();
            string status = "unknown";
            try {
                var reply = fetch(uri,token);
                status = "HTTP" + reply.Status;
                return reply;
            } catch (WebException error) {
                status = AssistantUpdate.ResponseStatus(error);
                if (remaining == 0 || !AssistantUpdate.Transient(error)) throw;
                if (error.Response != null) error.Response.Close();
            } finally {
                if (log != null) log("update file " + uri.Host + " " + status + " " + clock.ElapsedMilliseconds + "ms");
            }
            int delay = remaining-- == 2 ? 1000 : 2000;
            if (token.WaitHandle.WaitOne(delay)) token.ThrowIfCancellationRequested();
        }
    }

    static string StageCore(Version expected, string digest, string directory, Action<int> progress,
                            CancellationToken cancel, Func<Uri,CancellationToken,Reply> fetch, Action<string> log = null) {
        cancel.ThrowIfCancellationRequested();
        if (expected == null || expected.Build < 0 || expected.Revision >= 0 ||
            expected.Major > 65535 || expected.Minor > 65535 || expected.Build > 65535 ||
            digest == null || digest.Length != 64 ||
            !System.Text.RegularExpressions.Regex.IsMatch(digest, @"\A[0-9a-fA-F]{64}\z"))
            throw new InvalidDataException("更新清单缺少有效版本或校验值。");
        directory = Path.GetFullPath(directory);
        if ((File.GetAttributes(directory) & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != FileAttributes.Directory)
            throw new IOException("更新暂存目录无效。");
        foreach (string entry in Directory.EnumerateFileSystemEntries(directory))
            throw new IOException("更新暂存目录必须为空。");
        string version = expected.ToString(), name = "HextechAssistant-" + version + ".exe";
        string path = Path.Combine(directory, name);
        Uri uri = new Uri(Releases + version + "/" + name);
        bool created = false, verified = false;
        using (var limit = CancellationTokenSource.CreateLinkedTokenSource(cancel)) {
            limit.CancelAfter(TimeSpan.FromMinutes(20));
            var token = limit.Token;
            try {
                if (progress != null) progress(0);
                int remaining = 2;
                for (int redirects = 0; ; ++redirects) {
                    token.ThrowIfCancellationRequested();
                    using (var reply = OpenWithRetry(uri,token,fetch,ref remaining,log)) {
                        int code = reply.Status;
                        if ((code == 301 || code == 302 || code == 303 || code == 307 || code == 308)
                            && redirects < MaxRedirects) {
                            uri = Redirect(reply.Location);
                            continue;
                        }
                        if (code != 200) throw new InvalidDataException("更新下载响应异常，HTTP " + code);
                        token.ThrowIfCancellationRequested();
                        using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                                                         BufferSize, FileOptions.SequentialScan)) {
                            created = true;
                            Copy(reply, file, digest, progress, token);
                            file.Flush(true);
                        }
                    }
                    break;
                }
                token.ThrowIfCancellationRequested();
                CheckVersion(path,version);
                token.ThrowIfCancellationRequested();
                if (progress != null) progress(100);
                token.ThrowIfCancellationRequested();
                verified = true;
                return path;
            } catch (Exception error) {
                var web = error as WebException;
                string networkMessage = null;
                if (web != null) {
                    var http = web.Response as HttpWebResponse;
                    if (http != null) {
                        using (http) networkMessage = AssistantUpdate.IsLimited(http) ? "GitHub 限流，请稍后重试" :
                            "下载失败，HTTP " + (int)http.StatusCode;
                    } else if (AssistantUpdate.Transient(web)) networkMessage = "下载连接中断，请重试";
                    else networkMessage = AssistantUpdate.Failure(web);
                }
                cancel.ThrowIfCancellationRequested();
                if (token.IsCancellationRequested) throw new TimeoutException("更新下载超时。");
                if (web != null) throw new AssistantUpdate.UpdateFailure(networkMessage);
                throw;
            } finally {
                if (created && !verified) {
                    try { File.Delete(path); }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            }
        }
    }
}
