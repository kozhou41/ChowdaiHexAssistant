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

// Checks are read-only. Only an explicit update stages a release.
internal static class AssistantUpdate {
    const string Repository = "yuejianli-z/Hextech-ARAM-Cheat-Sheet";
    const string RawManifest = "https://raw.githubusercontent.com/" + Repository + "/main/assistant-latest.json";
    const string ApiManifest = "https://api.github.com/repos/" + Repository + "/contents/assistant-latest.json?ref=main";
    static long apiRetryTicks;
    sealed class ApiCooldown : Exception { }
    static bool IsLimited(HttpWebResponse response) {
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
    static Published RequestManifest(Uri address, CancellationToken cancel) {
        cancel.ThrowIfCancellationRequested();
        var request = (HttpWebRequest)WebRequest.Create(address);
        const int timeout = 5000;
        request.Timeout = request.ReadWriteTimeout = timeout;
        request.AllowAutoRedirect = false;
        request.CachePolicy = new System.Net.Cache.RequestCachePolicy(System.Net.Cache.RequestCacheLevel.NoCacheNoStore);
        request.UserAgent = "HextechAssistant-UpdateCheck";
        if (address.AbsoluteUri == ApiManifest) request.Accept = "application/vnd.github.raw+json";
        // ReadWriteTimeout only applies to a single read. Slow drips or a blocked
        // proxy lookup must not hold the button or delay the second endpoint.
        var call = Task.Run(delegate {
            using (var response = (HttpWebResponse)request.GetResponse()) {
                if (response.StatusCode != HttpStatusCode.OK)
                    throw new InvalidDataException();
                using (var stream = response.GetResponseStream()) return ReadManifest(stream, response.ContentLength);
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

    static Version PublishedVersion() { return ReadPublishedVersion(null); }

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
        return StageUpgrade(expected,directory,progress,cancel,out digest);
    }
    internal static string StageUpgrade(Version expected, string directory, Action<int> progress,
                                        CancellationToken cancel, out string digest) {
        digest = null;
        cancel.ThrowIfCancellationRequested();
        if (expected == null || expected.Build < 0 || expected.Revision >= 0)
            throw new InvalidDataException("更新版本无效。");
        EnsureTls();
        string pinned;
        try { pinned = UpgradeDigest(expected, uri => RequestManifest(uri,cancel)); }
        catch (WebException error) { throw new IOException(Failure(error)); }
        catch (ApiCooldown error) { throw new IOException(Failure(error)); }
        string path = PackageDownload.Stage(expected,pinned,directory,progress,cancel);
        digest = pinned;
        return path;
    }

    static Version ReadPublishedVersion(Action<string> record) {
        using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Rune.assistant.update")) {
            if (source == null) return null;
            Uri address;
            using (var reader = new StreamReader(source)) address = new Uri(reader.ReadToEnd());
            EnsureTls();
            return FetchVersion(address, delegate(Uri endpoint) {
                var clock = Stopwatch.StartNew();
                string status = "OK";
                try { return RequestVersion(endpoint); }
                catch (WebException error) {
                    var response = error.Response as HttpWebResponse;
                    status = response == null ? error.Status.ToString() : "HTTP" + (int)response.StatusCode;
                    throw;
                }
                catch (Exception error) { status = error.GetType().Name; throw; }
                finally {
                    if (record != null) record((endpoint.AbsoluteUri == RawManifest ? "raw" :
                        endpoint.AbsoluteUri == ApiManifest ? "api" : "custom") + "=" + status + "/" +
                        clock.ElapsedMilliseconds + "ms");
                }
            });
        }
    }

    internal sealed class Result {
        internal readonly string Message;
        // Set only if the published release is newer than both local copies.
        internal readonly Version Available;
        internal readonly bool Failed;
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
        try { return Compare(current, linked, ReadPublishedVersion(record)); }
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

    internal static string Stage(Version expected, string sha256, string directory, Action<int> progress, CancellationToken cancel) {
        return StageCore(expected, sha256, directory, progress, cancel, Fetch);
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
        if (info.ProductName != "海斗小抄" || info.ProductVersion != version || info.FileVersion != version + ".0")
            throw new InvalidDataException("下载的程序或版本不匹配。");
    }

    static string StageCore(Version expected, string digest, string directory, Action<int> progress,
                            CancellationToken cancel, Func<Uri,CancellationToken,Reply> fetch) {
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
                for (int redirects = 0; ; ++redirects) {
                    token.ThrowIfCancellationRequested();
                    using (var reply = fetch(uri,token)) {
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
                if (web != null && web.Response != null) web.Response.Close();
                cancel.ThrowIfCancellationRequested();
                if (token.IsCancellationRequested) throw new TimeoutException("更新下载超时。");
                if (web != null) throw new IOException("更新下载失败，" + web.Status);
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
