/* Offline keyword + speech/silence detection. No microphone, network or files written here. */
#include "c-api.h"
#include <stdlib.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <math.h>
typedef struct {
    const SherpaOnnxKeywordSpotter *spotter;
    const SherpaOnnxOnlineStream *stream;
#ifdef __APPLE__
    const SherpaOnnxOnlineStream *exitStream;
#endif
    const SherpaOnnxVoiceActivityDetector *vad;
    float window[512];
    int fill;
    int speech;
} MBDetector;

void mb_detector_free(MBDetector *d) {
    if (!d)
        return;
    if (d->stream)
        SherpaOnnxDestroyOnlineStream(d->stream);
#ifdef __APPLE__
    if (d->exitStream)
        SherpaOnnxDestroyOnlineStream(d->exitStream);
#endif
    if (d->spotter)
        SherpaOnnxDestroyKeywordSpotter(d->spotter);
    if (d->vad)
        SherpaOnnxDestroyVoiceActivityDetector(d->vad);
    free(d);
}

MBDetector *mb_detector_new(const char *base, const char *keywords, float score, float threshold) {
    if (!base || !keywords || !*keywords || strlen(base) > 3600 || strlen(keywords) > 8192)
        return NULL;
    char enc[4096], dec[4096], join[4096], tokens[4096], vad[4096];
    snprintf(enc, sizeof enc, "%s/encoder.onnx", base);
    snprintf(dec, sizeof dec, "%s/decoder.onnx", base);
    snprintf(join, sizeof join, "%s/joiner.onnx", base);
    snprintf(tokens, sizeof tokens, "%s/tokens.txt", base);
    snprintf(vad, sizeof vad, "%s/silero.onnx", base);
    SherpaOnnxKeywordSpotterConfig c = {0};
    c.feat_config.sample_rate = 16000;
    c.feat_config.feature_dim = 80;
    c.model_config.transducer.encoder = enc;
    c.model_config.transducer.decoder = dec;
    c.model_config.transducer.joiner = join;
    c.model_config.tokens = tokens;
    c.model_config.num_threads = 1;
    c.model_config.provider = "cpu";
    c.model_config.model_type = "zipformer2";
    c.max_active_paths = 4;
    c.num_trailing_blanks = 1;
    c.keywords_score = score;
    c.keywords_threshold = threshold;
    c.keywords_buf = keywords;
    c.keywords_buf_size = (int)strlen(keywords);
    MBDetector *d = calloc(1, sizeof *d);
    if (!d)
        return NULL;
    d->spotter = SherpaOnnxCreateKeywordSpotter(&c);
    if (!d->spotter)
        goto fail;
    d->stream = SherpaOnnxCreateKeywordStream(d->spotter);
    if (!d->stream)
        goto fail;
    SherpaOnnxVadModelConfig v = {0};
    v.silero_vad.model = vad;
    v.silero_vad.threshold = .47f;
    v.silero_vad.min_silence_duration = .36f;
    v.silero_vad.min_speech_duration = .11f;
    v.silero_vad.max_speech_duration = 25;
    v.silero_vad.window_size = 512;
    v.sample_rate = 16000;
    v.num_threads = 1;
    v.provider = "cpu";
    d->vad = SherpaOnnxCreateVoiceActivityDetector(&v, 32);
    if (!d->vad)
        goto fail;
    return d;
fail:
    mb_detector_free(d);
    return NULL;
}

void mb_reset(MBDetector *d) {
    if (!d)
        return;
#ifdef __APPLE__
    if (d->exitStream)
        SherpaOnnxDestroyOnlineStream(d->exitStream);
    d->exitStream = NULL;
#endif
    SherpaOnnxDestroyOnlineStream(d->stream);
    d->stream = SherpaOnnxCreateKeywordStream(d->spotter);
    SherpaOnnxVoiceActivityDetectorReset(d->vad);
    d->fill = d->speech = 0;
}

static int keyword(MBDetector *d, const SherpaOnnxOnlineStream *stream, const float *buf, int n) {
    int match = 0;
    SherpaOnnxOnlineStreamAcceptWaveform(stream, 16000, buf, n);
    while (SherpaOnnxIsKeywordStreamReady(d->spotter, stream)) {
        SherpaOnnxDecodeKeywordStream(d->spotter, stream);
        const SherpaOnnxKeywordResult *r = SherpaOnnxGetKeywordResult(d->spotter, stream);
        if (r && r->keyword && *r->keyword) {
            match |= !strcmp(r->keyword, "END") ? 4 : (!strcmp(r->keyword, "NATIVE") ? 8 : 2);
            SherpaOnnxResetKeywordStream(d->spotter, stream);
        }
        if (r)
            SherpaOnnxDestroyKeywordResult(r);
    }
    return match;
}

int mb_detect(MBDetector *d, const int16_t *pcm, int n, int enableKWS) {
    if (!d || !d->stream || !pcm || n < 1 || n > 2048)
        return -1;
    float buf[2048];
    int match = 0;
    for (int i = 0; i < n; i++) {
        buf[i] = pcm[i] * (1.0f / 32768.0f);
        d->window[d->fill++] = buf[i];
        if (d->fill == 512) {
            SherpaOnnxVoiceActivityDetectorAcceptWaveform(d->vad, d->window, 512);
            d->speech = SherpaOnnxVoiceActivityDetectorDetected(d->vad);
            while (!SherpaOnnxVoiceActivityDetectorEmpty(d->vad))
                SherpaOnnxVoiceActivityDetectorPop(d->vad);
            d->fill = 0;
        }
    }
    if (enableKWS) {
        match = keyword(d, d->stream, buf, n);
#ifdef __APPLE__
        if (enableKWS == 2) {
            // During full-duplex calls, check exit and stock assistant wake
            // at a second 80 ms analysis offset. Same weights and threshold.
            // Padding stays in the detector and never delays the audio path.
            if (!d->exitStream) {
                d->exitStream = SherpaOnnxCreateKeywordStream(d->spotter);
                if (!d->exitStream)
                    return -1;
                static const float silence[1280] = {0};
                SherpaOnnxOnlineStreamAcceptWaveform(d->exitStream, 16000, silence, 1280);
            }
            match |= keyword(d, d->exitStream, buf, n) & (4 | 8);
        }
#endif
    }
    return (d->speech ? 1 : 0) | match;
}

// Immutable local recognizer. Decoding is serialized on a worker, off the audio thread.
const SherpaOnnxOfflineRecognizer *mb_recognizer_new(const char *dir) {
    char model[4096], tok[4096];
    snprintf(model, sizeof model, "%s/model.int8.onnx", dir);
    snprintf(tok, sizeof tok, "%s/tokens.txt", dir);
    SherpaOnnxOfflineRecognizerConfig c = {0};
    c.feat_config.sample_rate = 16000;
    c.feat_config.feature_dim = 80;
    c.model_config.sense_voice.model = model;
    c.model_config.sense_voice.language = "zh";
    c.model_config.sense_voice.use_itn = 1;
    c.model_config.tokens = tok;
    c.model_config.num_threads = 3;
    c.model_config.provider = "cpu";
    c.decoding_method = "greedy_search";
    return SherpaOnnxCreateOfflineRecognizer(&c);
}
void mb_recognizer_free(const SherpaOnnxOfflineRecognizer *r) {
    if (r)
        SherpaOnnxDestroyOfflineRecognizer(r);
}
int mb_recognize(const SherpaOnnxOfflineRecognizer *r, const int16_t *pcm, int n, char *out,
                 int limit) {
    if (!r || n < 1 || n > 16000 * 80 || !pcm || !out || limit <= 0)
        return 0;
    out[0] = 0;
    const SherpaOnnxOfflineStream *s = SherpaOnnxCreateOfflineStream(r);
    float *samples = calloc(n, sizeof(float));
    if (!s || !samples) {
        if (s)
            SherpaOnnxDestroyOfflineStream(s);
        free(samples);
        return 0;
    }
    for (int i = 0; i < n; i++)
        samples[i] = pcm[i] / 32768.f;
    SherpaOnnxAcceptWaveformOffline(s, 16000, samples, n);
    SherpaOnnxDecodeOfflineStream(r, s);
    const SherpaOnnxOfflineRecognizerResult *result = SherpaOnnxGetOfflineStreamResult(s);
    if (result && result->text)
        snprintf(out, limit, "%s", result->text);
    if (result)
        SherpaOnnxDestroyOfflineRecognizerResult(result);
    free(samples);
    SherpaOnnxDestroyOfflineStream(s);
    return 1;
}
int mb_decode(const char *dir, const int16_t *pcm, int n, char *out, int limit) {
    const SherpaOnnxOfflineRecognizer *r = mb_recognizer_new(dir);
    int result = mb_recognize(r, pcm, n, out, limit);
    mb_recognizer_free(r);
    return result;
}

// Optional local narration. This model is instantiated only in the MeloTTS mode.
const SherpaOnnxOfflineTts *mb_speaker_new(const char *dir) {
    if (!dir || !*dir || strlen(dir) > 3600)
        return NULL;
    char model[4096], lexicon[4096], tokens[4096], rules[12288];
    snprintf(model, sizeof model, "%s/model.onnx", dir);
    snprintf(lexicon, sizeof lexicon, "%s/lexicon.txt", dir);
    snprintf(tokens, sizeof tokens, "%s/tokens.txt", dir);
    snprintf(rules, sizeof rules, "%s/date.fst,%s/number.fst,%s/new_heteronym.fst", dir, dir, dir);
    SherpaOnnxOfflineTtsConfig c = {0};
    c.model.vits.model = model;
    c.model.vits.lexicon = lexicon;
    c.model.vits.tokens = tokens;
    c.model.vits.noise_scale = 0.5f;
    c.model.vits.noise_scale_w = 0.6f;
    c.model.vits.length_scale = 1.f;
    c.model.num_threads = 3;
    c.model.provider = "cpu";
    c.max_num_sentences = 1;
    c.silence_scale = 0.4f;
    c.rule_fsts = rules;
    return SherpaOnnxCreateOfflineTts(&c);
}
void mb_speaker_free(const SherpaOnnxOfflineTts *tts) {
    if (tts)
        SherpaOnnxDestroyOfflineTts(tts);
}

const SherpaOnnxGeneratedAudio *mb_speak(const SherpaOnnxOfflineTts *tts, const char *text) {
    if (!tts || !text || !*text || strlen(text) > 1024)
        return NULL;
    SherpaOnnxGenerationConfig c = {0};
    c.speed = 1.18f;
    c.silence_scale = 0.45f;
    return SherpaOnnxOfflineTtsGenerateWithConfig(tts, text, &c, NULL, NULL);
}
void mb_speech_free(const SherpaOnnxGeneratedAudio *chunk) {
    if (chunk)
        SherpaOnnxDestroyOfflineTtsGeneratedAudio(chunk);
}
