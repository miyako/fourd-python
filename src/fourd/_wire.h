/*
 * The only part of the driver that uses more of lib4d_sql than its public API.
 *
 * Copyright (c) 2026 Keisuke Miyako
 * SPDX-License-Identifier: MIT
 */
#ifndef FOURD_PY_WIRE_H
#define FOURD_PY_WIRE_H

#include "fourd.h"

/* Connects and logs in. Unlike fourd_connect_ex() it tells the server which
 * picture formats are wanted, and the login is subject to the time limit. */
int wire_connect(FOURD *server, const char *host, unsigned int port, const char *user,
	const char *password, const char *image_types, const FOURD_OPTIONS *options);

/* Limits each wait for the server; 0 waits forever. */
void wire_set_timeout(FOURD *server, unsigned int milliseconds);

/* After a failed call: true if what the server sends next is not known to be
 * the start of a reply, so that the connection has to be given up. */
int wire_is_out_of_step(FOURD *server);

/* Closes the socket without a LOGOUT, and therefore without waiting. */
void wire_disconnect(FOURD *server);

#endif
