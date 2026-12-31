// The same pinned ONNX Runtime used by the keyword and speech engines.
#include "onnxruntime_c_api.h"
#include <stdint.h>
#include <stdlib.h>

typedef struct {
    const OrtApi *api;
    OrtEnv *env;
    OrtSession *session;
    OrtMemoryInfo *cpu;
} TurnEncoder;

static int ok(const OrtApi *api, OrtStatus *status) {
    if (!status)
        return 1;
    api->ReleaseStatus(status);
    return 0;
}

void mb_encoder_free(TurnEncoder *model) {
    if (!model)
        return;
    if (model->cpu)
        model->api->ReleaseMemoryInfo(model->cpu);
    if (model->session)
        model->api->ReleaseSession(model->session);
    if (model->env)
        model->api->ReleaseEnv(model->env);
    free(model);
}

TurnEncoder *mb_encoder_new(const char *path) {
    const OrtApi *api = OrtGetApiBase()->GetApi(ORT_API_VERSION);
    if (!api || !path)
        return NULL;
    TurnEncoder *model = calloc(1, sizeof *model);
    if (!model)
        return NULL;
    model->api = api;
    OrtSessionOptions *opt = NULL;
    if (!ok(api, api->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "OpenSpeaker", &model->env)) ||
        !ok(api, api->CreateSessionOptions(&opt)) || !ok(api, api->SetIntraOpNumThreads(opt, 2)) ||
        !ok(api, api->SetInterOpNumThreads(opt, 1)) ||
        !ok(api, api->AddSessionConfigEntry(opt, "session.intra_op.allow_spinning", "0")) ||
        !ok(api, api->CreateSession(model->env, path, opt, &model->session)) ||
        !ok(api, api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &model->cpu))) {
        if (opt)
            api->ReleaseSessionOptions(opt);
        mb_encoder_free(model);
        return NULL;
    }
    api->ReleaseSessionOptions(opt);
    return model;
}

int mb_encode(TurnEncoder *model, int64_t *ids, int n, float *out, int capacity) {
    if (!model || !ids || !out || n < 3 || n > 128 || capacity < 1024)
        return 0;
    const OrtApi *api = model->api;
    const char *names[3] = {"input_ids", "attention_mask", "token_type_ids"};
    const char *outputs[1] = {"last_hidden_state"};
    int64_t mask[128], segments[128] = {0}, dims[2] = {1, n};
    int64_t *buf[3] = {ids, mask, segments};
    OrtValue *inputs[3] = {NULL, NULL, NULL}, *result = NULL;
    OrtTensorTypeAndShapeInfo *shape = NULL;
    ONNXTensorElementDataType dtype;
    float *data = NULL;
    size_t count = 0;
    int success = 0;
    for (int i = 0; i < n; ++i)
        mask[i] = 1;
    for (int j = 0; j < 3; ++j)
        if (!ok(api, api->CreateTensorWithDataAsOrtValue(
                         model->cpu, buf[j], n * sizeof(int64_t), dims, 2,
                         ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64, &inputs[j])))
            goto done;
    if (!ok(api, api->Run(model->session, NULL, names, (const OrtValue *const *)inputs, 3, outputs,
                          1, &result)) ||
        !ok(api, api->GetTensorTypeAndShape(result, &shape)) ||
        !ok(api, api->GetTensorElementType(shape, &dtype)) ||
        dtype != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT ||
        !ok(api, api->GetTensorShapeElementCount(shape, &count)) || count != (size_t)n * 512 ||
        !ok(api, api->GetTensorMutableData(result, (void **)&data)) || !data)
        goto done;
    // A sentence vector plus a contextual token mean for very short utterances.
    for (int j = 0; j < 512; ++j) {
        out[j] = data[j];
        float sum = 0.f;
        for (int i = 1; i < n - 1; ++i)
            sum += data[i * 512 + j];
        out[j + 512] = sum / (n - 2);
    }
    success = 1;
done:
    if (shape)
        api->ReleaseTensorTypeAndShapeInfo(shape);
    if (result)
        api->ReleaseValue(result);
    for (int i = 0; i < 3; ++i)
        if (inputs[i])
            api->ReleaseValue(inputs[i]);
    return success;
}
