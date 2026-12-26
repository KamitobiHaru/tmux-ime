/*
 * Minimal C shim over the librime C API.
 *
 * The plugin's daemon is Python; calling librime directly through ctypes would
 * require mirroring the (versioned) RimeApi struct layout.  This shim is
 * compiled against the vendored rime_api.h and talks to librime through
 * dlopen(), so at runtime only librime.so.1 (or .so / .dylib) is needed.
 *
 * All strings returned to the caller are freshly malloc'd UTF-8 and must be
 * released with shim_free_strings().
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "rime_api.h"

static void *g_lib = NULL;
static RimeApi *g_api = NULL;
static RimeSessionId g_session = 0;
static int g_initialized = 0;

static int load_api(char *err, size_t errlen) {
    if (g_api) {
        return 0;
    }
    const char *libdir = getenv("IME_BAR_LIB_DIR");
    char local[1024];
    const char *names[] = {"librime.so.1", "librime.so", "librime.dylib", NULL};
    if (libdir && libdir[0]) {
        const char *suffixes[] = {"librime.so.1", "librime.so", "librime.dylib",
                                  NULL};
        for (int i = 0; suffixes[i]; ++i) {
            snprintf(local, sizeof(local), "%s/%s", libdir, suffixes[i]);
            g_lib = dlopen(local, RTLD_NOW | RTLD_GLOBAL);
            if (g_lib) {
                break;
            }
        }
    }
    for (int i = 0; !g_lib && names[i]; ++i) {
        g_lib = dlopen(names[i], RTLD_NOW | RTLD_GLOBAL);
    }
    if (!g_lib) {
        snprintf(err, errlen, "cannot load librime (tried librime.so.1/.so/.dylib): %s",
                 dlerror());
        return -1;
    }
    typedef RimeApi *(*get_api_fn)(void);
    get_api_fn get_api = (get_api_fn)dlsym(g_lib, "rime_get_api");
    if (!get_api) {
        snprintf(err, errlen, "librime has no rime_get_api symbol");
        return -1;
    }
    g_api = get_api();
    if (!g_api) {
        snprintf(err, errlen, "rime_get_api returned NULL");
        return -1;
    }
    if (!g_api->setup || !g_api->initialize || !g_api->start_maintenance ||
        !g_api->join_maintenance_thread || !g_api->create_session ||
        !g_api->destroy_session || !g_api->process_key || !g_api->get_input ||
        !g_api->candidate_list_begin || !g_api->candidate_list_next ||
        !g_api->candidate_list_end || !g_api->select_candidate ||
        !g_api->get_commit || !g_api->free_commit || !g_api->clear_composition ||
        !g_api->select_schema || !g_api->finalize) {
        snprintf(err, errlen, "librime is too old or missing required API functions");
        return -1;
    }
    return 0;
}

int shim_init(const char *shared_data_dir, const char *user_data_dir,
              const char *log_dir, const char *schema_id, char *err,
              size_t errlen) {
    if (g_initialized) {
        return 0;
    }
    if (load_api(err, errlen) != 0) {
        return -1;
    }
    RimeTraits traits = {0};
    RIME_STRUCT_INIT(RimeTraits, traits);
    traits.shared_data_dir = shared_data_dir;
    traits.user_data_dir = user_data_dir;
    traits.distribution_name = "tmux-pinyin-bar";
    traits.distribution_code_name = "rime";
    traits.distribution_version = "1";
    traits.app_name = "rime.tmux_pinyin_bar";
    traits.min_log_level = 1;
    traits.log_dir = log_dir;

    g_api->setup(&traits);
    g_api->initialize(&traits);
    g_api->start_maintenance(True);
    g_api->join_maintenance_thread();

    g_session = g_api->create_session();
    if (!g_session) {
        snprintf(err, errlen, "librime create_session failed");
        return -1;
    }
    if (schema_id && schema_id[0] &&
        !g_api->select_schema(g_session, schema_id)) {
        snprintf(err, errlen, "librime could not select schema %s", schema_id);
        return -1;
    }
    g_initialized = 1;
    return 0;
}

int shim_process_key(int keysym, int mask) {
    if (!g_initialized) {
        return -1;
    }
    return g_api->process_key(g_session, keysym, mask) ? 1 : 0;
}

const char *shim_get_input(void) {
    if (!g_initialized) {
        return NULL;
    }
    const char *s = g_api->get_input(g_session);
    return s ? s : "";
}

int shim_get_candidates(char **out, int max) {
    if (!g_initialized || !out || max <= 0) {
        return 0;
    }
    RimeCandidateListIterator it;
    memset(&it, 0, sizeof(it));
    if (!g_api->candidate_list_begin(g_session, &it)) {
        return 0;
    }
    int n = 0;
    while (n < max && g_api->candidate_list_next(&it)) {
        if (it.candidate.text) {
            out[n++] = strdup(it.candidate.text);
        }
    }
    g_api->candidate_list_end(&it);
    return n;
}

int shim_get_candidates_ex(char **out, int max) {
    if (!g_initialized || !out || max <= 0) {
        return 0;
    }
    RimeCandidateListIterator it;
    memset(&it, 0, sizeof(it));
    if (!g_api->candidate_list_begin(g_session, &it)) {
        return 0;
    }
    int n = 0;
    while (n < max && g_api->candidate_list_next(&it)) {
        if (!it.candidate.text) {
            continue;
        }
        const char *text = it.candidate.text;
        const char *comment = it.candidate.comment ? it.candidate.comment : "";
        size_t len = strlen(text) + 1 + strlen(comment);
        char *buf = (char *)malloc(len + 1);
        if (!buf) {
            break;
        }
        snprintf(buf, len + 1, "%s\t%s", text, comment);
        out[n++] = buf;
    }
    g_api->candidate_list_end(&it);
    return n;
}

void shim_free_strings(char **out, int n) {
    if (!out) {
        return;
    }
    for (int i = 0; i < n; ++i) {
        free(out[i]);
    }
}

int shim_select(int index, char *commit_buf, size_t buflen) {
    if (!g_initialized || index < 0) {
        return -1;
    }
    if (commit_buf && buflen) {
        commit_buf[0] = '\0';
    }
    if (!g_api->select_candidate(g_session, (size_t)index)) {
        return -1;
    }
    /* Do not drain the commit buffer here: the caller reads it via
     * shim_get_commit() after deciding whether the composition is finished. */
    return 0;
}

void shim_clear(void) {
    if (g_initialized) {
        g_api->clear_composition(g_session);
    }
}

int shim_get_commit(char *buf, size_t buflen) {
    if (!g_initialized) {
        return -1;
    }
    if (buf && buflen) {
        buf[0] = '\0';
    }
    RimeCommit commit = {0};
    RIME_STRUCT_INIT(RimeCommit, commit);
    if (!g_api->get_commit(g_session, &commit)) {
        return 0;
    }
    if (commit.text && buf && buflen) {
        snprintf(buf, buflen, "%s", commit.text);
    }
    g_api->free_commit(&commit);
    return 1;
}

int shim_commit_composition(void) {
    if (!g_initialized) {
        return -1;
    }
    return g_api->commit_composition(g_session) ? 1 : 0;
}

int shim_get_context_info(char *preedit, size_t plen, char *preview,
                          size_t vlen, int *comp_len, int *cursor_pos) {
    if (!g_initialized) {
        return -1;
    }
    RimeContext ctx = {0};
    RIME_STRUCT_INIT(RimeContext, ctx);
    if (!g_api->get_context(g_session, &ctx)) {
        return -1;
    }
    if (preedit && plen) {
        snprintf(preedit, plen, "%s",
                 ctx.composition.preedit ? ctx.composition.preedit : "");
    }
    if (preview && vlen) {
        snprintf(preview, vlen, "%s",
                 ctx.commit_text_preview ? ctx.commit_text_preview : "");
    }
    if (comp_len) {
        *comp_len = ctx.composition.length;
    }
    if (cursor_pos) {
        *cursor_pos = ctx.composition.cursor_pos;
    }
    g_api->free_context(&ctx);
    return 0;
}

int shim_get_caret_pos(void) {
    if (!g_initialized || !g_api->get_caret_pos) {
        return -1;
    }
    return (int)g_api->get_caret_pos(g_session);
}

void shim_set_caret_pos(int pos) {
    if (g_initialized && g_api->set_caret_pos && pos >= 0) {
        g_api->set_caret_pos(g_session, (size_t)pos);
    }
}

void shim_set_option(const char *name, int value) {
    if (g_initialized && name) {
        g_api->set_option(g_session, name, value ? True : False);
    }
}

const char *shim_version(void) {
    if (!g_api || !g_api->get_version) {
        return "";
    }
    const char *v = g_api->get_version();
    return v ? v : "";
}

void shim_destroy(void) {
    if (g_initialized) {
        if (g_session) {
            g_api->destroy_session(g_session);
            g_session = 0;
        }
        g_api->finalize();
        g_initialized = 0;
    }
    if (g_lib) {
        dlclose(g_lib);
        g_lib = NULL;
    }
    g_api = NULL;
}
