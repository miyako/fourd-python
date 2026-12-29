/*
 * The only part of the driver that uses more of lib4d_sql than its public API.
 *
 * The library is compiled in from a pinned submodule, so its private header is
 * as stable as its public one.
 *
 * Copyright (c) 2026 Keisuke Miyako
 * SPDX-License-Identifier: MIT
 */
#include "_wire.h"
#include "fourd_int.h"

static char *copy_string(const char *text)
{
	size_t size = strlen(text) + 1;
	char *copy = malloc(size);

	if (copy) {
		memcpy(copy, text, size);
	}
	return copy;
}

void wire_set_timeout(FOURD *server, unsigned int milliseconds)
{
#ifdef _WIN32
	DWORD timeout = milliseconds;
#else
	struct timeval timeout;

	timeout.tv_sec = (time_t)(milliseconds / 1000);
	timeout.tv_usec = (suseconds_t)(milliseconds % 1000 * 1000);
#endif
	if (server->connected) {
		setsockopt(server->socket, SOL_SOCKET, SO_RCVTIMEO, (const char *)&timeout, sizeof(timeout));
		setsockopt(server->socket, SOL_SOCKET, SO_SNDTIMEO, (const char *)&timeout, sizeof(timeout));
	}
}

static int open_socket(FOURD *server, const char *host, unsigned int port, unsigned int timeout)
{
	int status = fourd_socket_connect(server, host, port, timeout);

	if (status == FOURD_OK) {
		wire_set_timeout(server, timeout);
	}
	return status;
}

int wire_connect(FOURD *server, const char *host, unsigned int port, const char *user,
	const char *password, const char *image_types, const FOURD_OPTIONS *options)
{
	FOURD_INTERNAL *internal = fourd_internal(server);
	unsigned int timeout = options->connect_timeout_ms;
	int status;

	internal->options = *options;
	internal->port = port;
	internal->host = copy_string(host);
	internal->tls_hostname = options->tls_hostname ? copy_string(options->tls_hostname) : NULL;
	if (!internal->host || (options->tls_hostname && !internal->tls_hostname)) {
		fourd_set_error(server, -1, "out of memory");
		return FOURD_ERROR;
	}
	snprintf(internal->protocol_version, sizeof(internal->protocol_version), "13.0");
	internal->options.protocol_version = internal->protocol_version;

	status = open_socket(server, host, port, timeout);
	if (status == FOURD_OK && options->tls_mode != FOURD_TLS_DISABLED) {
		status = fourd_tls_start(server, options->tls_mode);
		if (status != FOURD_OK && options->tls_mode == FOURD_TLS_PREFERRED) {
			fourd_socket_disconnect(server);
			status = open_socket(server, host, port, timeout);
			if (status == FOURD_OK) {
				fourd_set_error(server, 0, "");
			}
		}
	}
	if (status == FOURD_OK) {
		wire_set_timeout(server, timeout); /* fourd_tls_start() resets it */
		status = fourd_protocol_login(server, user, password, image_types);
	}
	if (status != FOURD_OK) {
		fourd_socket_disconnect(server);
	}
	/* These belong to the caller. */
	internal->options.tls_ca_file = internal->options.tls_cert_file = NULL;
	internal->options.tls_key_file = internal->options.tls_hostname = NULL;
	return status;
}

int wire_is_out_of_step(FOURD *server)
{
	FOURD_LONG8 code = server->error_code;

	/* -1 is the library's own code: network failures and malformed replies. */
	if (!server->connected || code == -1) {
		return 1;
	}
#if FOURD_VERSION_MAJOR > 2 || FOURD_VERSION_MINOR > 0 || FOURD_VERSION_PATCH > 0
	return fourd_internal(server)->out_of_step;
#else
	/* The server refused the request before reading its parameters, and will
	 * take them for the next command. 3005 (unknown statement) is harmless. */
	if (code >= 3000 && code <= 3014 && code != 3005) {
		return 1;
	}
	/* A cell carried an error; the rest of the page was left unread. */
	return strncmp(server->error_string, "server reported an error for", 28) == 0;
#endif
}

void wire_disconnect(FOURD *server)
{
	fourd_socket_disconnect(server);
}
