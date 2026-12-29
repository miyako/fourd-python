/*
 * fourd - the native half of the driver.
 *
 * Deliberately thin: connect, execute, fetch a page as Python objects, close.
 * Everything that needs no C is in Python. Written against the limited API of
 * CPython 3.10, so one binary serves that version and all later ones.
 *
 * Rules that keep this safe with threads:
 *
 *  - `lock` is held around every use of the library's connection, and never
 *    while Python code can run. It is taken with the GIL released.
 *  - `result.busy` protects the buffered rows, which are read with the GIL held
 *    but while Python code may run (a garbage collection is enough).
 *  - `wake` is a second handle to the socket, touched only with the GIL held.
 *    It lets interrupt() end a call that is waiting in another thread without
 *    a race for the first handle.
 *
 * Copyright (c) 2026 Keisuke Miyako
 * SPDX-License-Identifier: MIT
 */
#define PY_SSIZE_T_CLEAN
#ifndef Py_LIMITED_API
# define Py_LIMITED_API 0x030A0000
#endif
#include <Python.h>
#include <pythread.h>

#include <limits.h>
#include <string.h>

#include "_wire.h"

#ifdef _WIN32
# include <process.h>
# define current_process() ((long)_getpid())
#else
# include <fcntl.h>
# include <pthread.h>
# include <signal.h>
# define current_process() ((long)getpid())
#endif

/* How long close() waits for the server to say goodbye. */
#define LOGOUT_TIMEOUT_MS 5000

typedef struct {
	PyObject *error; /* _native.Error(sqlstate or None, code, message) */
	PyObject *result_type;
	PyObject *date;
	PyObject *datetime;
	PyObject *timedelta;
} module_state;

/* A result whose Python object is gone; closed with the next request. */
typedef struct pending_result {
	FOURD_RESULT *result;
	struct pending_result *next;
} pending_result;

typedef struct {
	PyObject_HEAD
	FOURD *server;
	PyThread_type_lock lock;
	SOCKET wake;
	pending_result *pending;
	long process;
	int interrupted;
	int closed;
} connection;

typedef struct {
	PyObject_HEAD
	connection *owner;
	FOURD_RESULT *result; /* NULL once closed */
	int busy;
} result_object;

typedef struct {
	FOURD_LONG8 code;
	char message[ERROR_STRING_LENGTH];
} failure;

static struct PyModuleDef native_module;

/* ------------------------------------------------------------------------ */
/* Sockets and signals                                                      */
/* ------------------------------------------------------------------------ */

static SOCKET duplicate_socket(SOCKET fd)
{
#ifdef _WIN32
	WSAPROTOCOL_INFOW info;

	if (WSADuplicateSocketW(fd, GetCurrentProcessId(), &info) != 0) {
		return INVALID_SOCKET;
	}
	return WSASocketW(FROM_PROTOCOL_INFO, FROM_PROTOCOL_INFO, FROM_PROTOCOL_INFO, &info, 0,
		WSA_FLAG_OVERLAPPED | WSA_FLAG_NO_HANDLE_INHERIT);
#else
	return fcntl(fd, F_DUPFD_CLOEXEC, 0);
#endif
}

static void close_wake(connection *self)
{
	if (self->wake != INVALID_SOCKET) {
		closesocket(self->wake);
		self->wake = INVALID_SOCKET;
	}
}

#ifdef _WIN32
typedef int signal_state;
# define hold_signals(state) ((void)(state))
# define restore_signals(state) ((void)(state))
#else
/* The library treats an interrupted read as a lost connection. That is right
 * for Ctrl-C, but not for signals that merely tell something. */
typedef sigset_t signal_state;

static void hold_signals(signal_state *state)
{
	static const int harmless[] = {SIGCHLD, SIGWINCH, SIGUSR1, SIGUSR2, SIGIO, SIGURG, SIGPROF, SIGVTALRM};
	sigset_t set;
	size_t i;

	sigemptyset(&set);
	for (i = 0; i < sizeof(harmless) / sizeof(harmless[0]); i++) {
		sigaddset(&set, harmless[i]);
	}
	pthread_sigmask(SIG_BLOCK, &set, state);
}

static void restore_signals(const signal_state *state)
{
	pthread_sigmask(SIG_SETMASK, state, NULL);
}
#endif

/* ------------------------------------------------------------------------ */
/* Errors                                                                   */
/* ------------------------------------------------------------------------ */

static void set_error(module_state *state, const char *sqlstate, long long code, const char *message)
{
	PyObject *text = PyUnicode_DecodeUTF8(message, (Py_ssize_t)strlen(message), "replace");
	PyObject *args = text ? Py_BuildValue("(zLN)", sqlstate, code, text) : NULL;

	if (args) {
		PyErr_SetObject(state->error, args);
		Py_DECREF(args);
	}
}

static void note_failure(failure *f, const FOURD *server)
{
	f->code = server->error_code;
	memcpy(f->message, server->error_string, sizeof(f->message));
	f->message[sizeof(f->message) - 1] = '\0';
}

/* ------------------------------------------------------------------------ */
/* One request at a time                                                    */
/* ------------------------------------------------------------------------ */

static int check_usable(connection *self, module_state *state)
{
	if (self->closed) {
		set_error(state, "08003", 0, "The connection is closed");
	} else if (self->process != current_process()) {
		set_error(state, "08003", 0, "The connection was opened by another process; connect again after a fork");
	} else if (self->interrupted) {
		set_error(state, "08S01", -1, "The connection was interrupted");
	} else if (!self->server->connected) {
		set_error(state, "08S01", -1, "The connection to the 4D SQL server was lost");
	} else {
		return 1;
	}
	return 0;
}

/* Everything from here to end_of_request() runs without the GIL. */

static void close_statement(FOURD *server, FOURD_RESULT *result)
{
	if (result->id_statement != 0 && server->connected
			&& fourd_close_statement(result) != FOURD_OK && wire_is_out_of_step(server)) {
		wire_disconnect(server);
	}
	result->id_statement = 0; /* fourd_free_result() has nothing left to do */
}

static void close_pending(FOURD *server, pending_result *pending)
{
	while (pending) {
		pending_result *next = pending->next;

		close_statement(server, pending->result);
		fourd_free_result(pending->result);
		free(pending);
		pending = next;
	}
}

static int all_rows_buffered(const FOURD_RESULT *result)
{
	return result->first_row + result->row_count_sent >= result->row_count;
}

/* ------------------------------------------------------------------------ */

/* Turns a failed request into an exception, or into the one that a signal
 * handler raised (KeyboardInterrupt). */
static void request_failed(connection *self, module_state *state, const failure *f)
{
	if (!self->server->connected) {
		close_wake(self);
	}
	if (PyErr_CheckSignals() != 0) {
		return;
	}
	if (self->interrupted) {
		set_error(state, "08S01", -1, "The connection was interrupted");
	} else {
		set_error(state, f->code == -1 ? "08S01" : NULL, f->code, f->message);
	}
}

#define BEGIN_REQUEST(self) { \
	pending_result *pending_ = (self)->pending; \
	signal_state signals_; \
	(self)->pending = NULL; \
	Py_BEGIN_ALLOW_THREADS \
	PyThread_acquire_lock((self)->lock, WAIT_LOCK); \
	hold_signals(&signals_); \
	close_pending((self)->server, pending_);

#define END_REQUEST(self) \
	restore_signals(&signals_); \
	PyThread_release_lock((self)->lock); \
	Py_END_ALLOW_THREADS }

/* ------------------------------------------------------------------------ */
/* Values from 4D                                                           */
/* ------------------------------------------------------------------------ */

static PyObject *date_to_python(module_state *state, const FOURD_TIMESTAMP *ts)
{
	int year = ts->year, month = (unsigned char)ts->mounth, day = (unsigned char)ts->day;
	unsigned int ms = ts->milli;
	PyObject *value;

	if (year == 0 && month == 0 && day == 0 && ms == 0) {
		Py_RETURN_NONE; /* 4D's empty date */
	}
	if (ms == 0) {
		value = PyObject_CallFunction(state->date, "iii", year, month, day);
	} else {
		value = PyObject_CallFunction(state->datetime, "iiiIIII", year, month, day,
			ms / 3600000, ms / 60000 % 60, ms / 1000 % 60, ms % 1000 * 1000);
	}
	if (!value && PyErr_ExceptionMatches(PyExc_ValueError)) {
		char message[128];

		PyErr_Clear();
		snprintf(message, sizeof(message),
			"Python has no date for %04d-%02d-%02d; CAST the column to VARCHAR", year, month, day);
		set_error(state, "22007", 0, message);
	}
	return value;
}

static PyObject *cell_to_python(module_state *state, FOURD_TYPE type, const void *cell)
{
	if (!cell) {
		Py_RETURN_NONE;
	}
	switch (type) {
		case VK_BOOLEAN:
			return PyBool_FromLong(*(const FOURD_BOOLEAN *)cell != 0);
		case VK_BYTE:
		case VK_WORD:
			return PyLong_FromLong(*(const FOURD_WORD *)cell);
		case VK_LONG:
			return PyLong_FromLong(*(const FOURD_LONG *)cell);
		case VK_LONG8:
			return PyLong_FromLongLong(*(const FOURD_LONG8 *)cell);
		case VK_REAL:
			return PyFloat_FromDouble(*(const FOURD_REAL *)cell);
		case VK_TIME:
		case VK_TIMESTAMP:
			return date_to_python(state, cell);
		case VK_DURATION: {
			long long ms = *(const FOURD_DURATION *)cell;
			PyObject *value = PyObject_CallFunction(state->timedelta, "iiiL", 0, 0, 0, ms);

			if (!value && PyErr_ExceptionMatches(PyExc_OverflowError)) {
				PyErr_Clear();
				set_error(state, "22008", 0, "Time out of Python's range; CAST the column to VARCHAR");
			}
			return value;
		}
		case VK_STRING:
		case VK_TEXT: {
			const FOURD_STRING *text = cell;
			int order = -1; /* little-endian, and a leading U+FEFF is text */

			/* A lone surrogate is legal in 4D and must not cost the row. */
			return PyUnicode_DecodeUTF16((const char *)text->data, (Py_ssize_t)text->length * 2,
				"surrogatepass", &order);
		}
		case VK_BLOB:
		case VK_IMAGE:
		case VK_BLOB_OBJ: {
			const FOURD_BLOB *blob = cell;

			return PyBytes_FromStringAndSize(blob->data, blob->length);
		}
		default:
			set_error(state, "HYC00", 0,
				"Columns of type VK_FLOAT are not supported; CAST them to REAL or VARCHAR");
			return NULL;
	}
}

static PyObject *row_to_python(module_state *state, FOURD_RESULT *result, int columns)
{
	PyObject *row = PyTuple_New(columns);
	int i;

	for (i = 0; row && i < columns; i++) {
		PyObject *value = cell_to_python(state, fourd_get_column_type(result, (unsigned int)i),
			fourd_field(result, (unsigned int)i));

		if (!value || PyTuple_SetItem(row, i, value) != 0) {
			Py_CLEAR(row);
		}
	}
	return row;
}

/* ------------------------------------------------------------------------ */
/* Values to 4D                                                             */
/* ------------------------------------------------------------------------ */

typedef struct {
	FOURD_TYPE type;
	union {
		FOURD_BOOLEAN boolean;
		FOURD_LONG number;
		FOURD_LONG8 big;
		FOURD_REAL real;
		FOURD_DURATION duration;
		FOURD_TIMESTAMP timestamp;
		FOURD_STRING text;
		FOURD_BLOB blob;
	} u;
	PyObject *owner; /* keeps the bytes alive */
} parameter;

static void free_parameters(parameter *params, Py_ssize_t count)
{
	Py_ssize_t i;

	for (i = 0; params && i < count; i++) {
		Py_XDECREF(params[i].owner);
	}
	PyMem_Free(params);
}

static int read_parameter(module_state *state, PyObject *value, parameter *p)
{
	char *data;
	Py_ssize_t size;

	if (PyBool_Check(value)) {
		p->type = VK_BOOLEAN;
		p->u.boolean = value == Py_True;
	} else if (PyLong_Check(value)) {
		int overflow;
		long long number = PyLong_AsLongLongAndOverflow(value, &overflow);

		if (overflow) {
			set_error(state, "22003", 0, "The integer does not fit into 64 bits");
			return 0;
		}
		if (number >= INT32_MIN && number <= INT32_MAX) {
			p->type = VK_LONG;
			p->u.number = (FOURD_LONG)number;
		} else {
			p->type = VK_LONG8;
			p->u.big = number;
		}
	} else if (PyFloat_Check(value)) {
		p->type = VK_REAL;
		p->u.real = PyFloat_AsDouble(value);
	} else if (PyUnicode_Check(value)) {
		p->owner = PyUnicode_AsEncodedString(value, "utf-16-le", "surrogatepass");
		if (!p->owner || PyBytes_AsStringAndSize(p->owner, &data, &size) != 0) {
			return 0;
		}
		if (size / 2 > INT32_MAX / 2) {
			set_error(state, "22001", 0, "The text is too long");
			return 0;
		}
		p->type = VK_STRING;
		p->u.text.length = (int32_t)(size / 2);
		p->u.text.data = (unsigned char *)data;
	} else if (PyBytes_Check(value)) {
		p->owner = Py_NewRef(value);
		if (PyBytes_AsStringAndSize(value, &data, &size) != 0) {
			return 0;
		}
		if (size > INT32_MAX) {
			set_error(state, "22001", 0, "The binary value is too long");
			return 0;
		}
		p->type = VK_BLOB;
		p->u.blob.length = (int32_t)size;
		p->u.blob.data = data;
	} else if (PyTuple_Check(value) && PyTuple_Size(value) == 1) { /* (milliseconds,) */
		long long ms;

		if (!PyArg_ParseTuple(value, "L", &ms)) {
			return 0;
		}
		p->type = VK_DURATION;
		p->u.duration = ms;
	} else if (PyTuple_Check(value)) { /* (year, month, day, milliseconds) */
		int year, month, day;
		unsigned int ms;

		if (!PyArg_ParseTuple(value, "iiiI", &year, &month, &day, &ms)) {
			return 0;
		}
		p->type = VK_TIMESTAMP;
		p->u.timestamp.year = (int16_t)year;
		p->u.timestamp.mounth = (char)month;
		p->u.timestamp.day = (char)day;
		p->u.timestamp.milli = ms;
	} else {
		PyErr_SetString(PyExc_TypeError, "parameters must be bool, int, float, str or bytes");
		return 0;
	}
	return 1;
}

/* ------------------------------------------------------------------------ */
/* Results                                                                  */
/* ------------------------------------------------------------------------ */

static PyObject *result_next_page(PyObject *op, PyObject *ignored)
{
	result_object *self = (result_object *)op;
	module_state *state = PyType_GetModuleState(Py_TYPE(op));
	FOURD_RESULT *result = self->result;
	PyObject *rows;
	int columns, step = 0;

	(void)ignored;
	if (!result) {
		Py_RETURN_NONE;
	}
	if (self->busy) {
		set_error(state, "HY010", 0, "The cursor is in use by another thread");
		return NULL;
	}
	if ((unsigned int)(result->numRow + 1) >= result->row_count) {
		Py_RETURN_NONE;
	}
	self->busy = 1;
	if ((unsigned int)(result->numRow + 1) < result->first_row + result->row_count_sent) {
		step = fourd_next_row(result); /* only counts */
	} else {
		FOURD *server = self->owner->server;
		failure f;

		if (!check_usable(self->owner, state)) {
			self->busy = 0;
			return NULL;
		}
		memset(&f, 0, sizeof(f));
		BEGIN_REQUEST(self->owner)
		if (server->connected) {
			step = fourd_next_row(result);
			if (step < 0) {
				note_failure(&f, server);
				if (wire_is_out_of_step(server)) {
					wire_disconnect(server);
				}
			} else if (all_rows_buffered(result)) {
				close_statement(server, result);
			}
		} else {
			step = -1;
			f.code = -1;
			strcpy(f.message, "The connection to the 4D SQL server was lost");
		}
		END_REQUEST(self->owner)
		if (step < 0) {
			self->busy = 0;
			request_failed(self->owner, state, &f);
			return NULL;
		}
	}

	columns = fourd_num_columns(result);
	rows = PyList_New(0);
	while (rows && step == 1) {
		PyObject *row = row_to_python(state, result, columns);

		if (!row) {
			/* Hand out the rows before it first; the next call fails. */
			result->numRow--;
			if (PyList_Size(rows) > 0 && PyErr_ExceptionMatches(state->error)) {
				PyErr_Clear();
			} else {
				Py_CLEAR(rows);
			}
			break;
		}
		if (PyList_Append(rows, row) != 0) {
			Py_CLEAR(rows);
		}
		Py_DECREF(row);
		step = (unsigned int)(result->numRow + 1) < result->first_row + result->row_count_sent
			? fourd_next_row(result) : 0;
	}
	self->busy = 0;
	return rows;
}

static PyObject *result_close(PyObject *op, PyObject *ignored)
{
	result_object *self = (result_object *)op;
	FOURD_RESULT *result = self->result;

	(void)ignored;
	if (!result) {
		Py_RETURN_NONE;
	}
	if (self->busy) {
		set_error(PyType_GetModuleState(Py_TYPE(op)), "HY010", 0, "The cursor is in use by another thread");
		return NULL;
	}
	self->result = NULL;
	if (self->owner->process == current_process()) {
		BEGIN_REQUEST(self->owner)
		close_statement(self->owner->server, result);
		fourd_free_result(result);
		END_REQUEST(self->owner)
	}
	if (PyErr_CheckSignals() != 0) {
		return NULL;
	}
	Py_RETURN_NONE;
}

static void result_dealloc(PyObject *op)
{
	result_object *self = (result_object *)op;
	PyTypeObject *type = Py_TYPE(op);
	freefunc release = (freefunc)PyType_GetSlot(type, Py_tp_free);

	if (self->result) {
		/* No network here: this may run at any time, in any thread. */
		pending_result *pending = malloc(sizeof(*pending));

		if (pending) {
			pending->result = self->result;
			pending->next = self->owner->pending;
			self->owner->pending = pending;
		}
	}
	Py_XDECREF((PyObject *)self->owner);
	release(op);
	Py_DECREF((PyObject *)type);
}

static PyMethodDef result_methods[] = {
	{"next_page", result_next_page, METH_NOARGS, NULL},
	{"close", result_close, METH_NOARGS, NULL},
	{NULL, NULL, 0, NULL},
};

static PyType_Slot result_slots[] = {
	{Py_tp_dealloc, result_dealloc},
	{Py_tp_methods, result_methods},
	{0, NULL},
};

static PyType_Spec result_spec = {
	.name = "fourd._native.Result",
	.basicsize = sizeof(result_object),
	.flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_DISALLOW_INSTANTIATION,
	.slots = result_slots,
};

/* ------------------------------------------------------------------------ */
/* Connections                                                              */
/* ------------------------------------------------------------------------ */

static PyObject *describe_columns(FOURD_RESULT *result)
{
	int count = fourd_num_columns(result), i;
	PyObject *columns = PyTuple_New(count);

	for (i = 0; columns && i < count; i++) {
		const char *name = fourd_get_column_name(result, (unsigned int)i);
		PyObject *text = PyUnicode_DecodeUTF8(name, (Py_ssize_t)strlen(name), "replace");
		PyObject *column = text
			? Py_BuildValue("(Ni)", text, (int)fourd_get_column_type(result, (unsigned int)i)) : NULL;

		if (!column || PyTuple_SetItem(columns, i, column) != 0) {
			Py_CLEAR(columns);
		}
	}
	return columns;
}

/* execute(sql, parameters) -> (columns or None, row count, Result or None) */
static PyObject *connection_execute(PyObject *op, PyObject *args)
{
	connection *self = (connection *)op;
	module_state *state = PyType_GetModuleState(Py_TYPE(op));
	FOURD *server = self->server;
	FOURD_RESULT *result = NULL;
	FOURD_LONG8 count = -1;
	PyObject *sql_object, *values, *columns, *wrapper;
	parameter *params = NULL;
	Py_ssize_t given, i;
	const char *sql;
	failure f;
	int is_set = 0;

	if (!PyArg_ParseTuple(args, "UO!:execute", &sql_object, &PyTuple_Type, &values)) {
		return NULL;
	}
	sql = PyUnicode_AsUTF8AndSize(sql_object, NULL);
	if (!sql || !check_usable(self, state)) {
		return NULL;
	}
	given = PyTuple_Size(values);
	if (given > 0) {
		params = PyMem_Calloc((size_t)given, sizeof(*params));
		if (!params) {
			return PyErr_NoMemory();
		}
	}
	for (i = 0; i < given; i++) {
		if (!read_parameter(state, PyTuple_GetItem(values, i), &params[i])) {
			free_parameters(params, given);
			return NULL;
		}
	}

	memset(&f, 0, sizeof(f));
	BEGIN_REQUEST(self)
	if (server->connected) {
		FOURD_STATEMENT *request = fourd_prepare_statement(server, sql);
		int ok = request != NULL;

		for (i = 0; ok && i < given; i++) {
			ok = fourd_bind_param(request, (unsigned int)i, params[i].type, &params[i].u) == FOURD_OK;
		}
		if (ok) {
			result = fourd_exec_statement(request);
			if (!result) {
				note_failure(&f, server);
				if (wire_is_out_of_step(server)) {
					wire_disconnect(server);
				}
			}
		} else {
			f.code = -2;
		}
		fourd_free_statement(request);
	} else {
		f.code = -1;
		strcpy(f.message, "The connection to the 4D SQL server was lost");
	}
	if (result) {
		is_set = result->resultType == RESULT_SET;
		count = is_set ? fourd_num_rows(result) : fourd_affected_rows(server);
		if (!is_set || all_rows_buffered(result)) {
			close_statement(server, result);
		}
		if (!is_set) {
			fourd_free_result(result);
		}
	}
	END_REQUEST(self)
	free_parameters(params, given);

	if (!result) {
		if (f.code == -2) {
			return PyErr_NoMemory();
		}
		request_failed(self, state, &f);
		return NULL;
	}
	if (!is_set) {
		return Py_BuildValue("(OLO)", Py_None, (long long)count, Py_None);
	}
	wrapper = PyType_GenericAlloc((PyTypeObject *)state->result_type, 0);
	if (!wrapper) {
		result->id_statement = 0;
		return NULL; /* out of memory; the connection still lists the result */
	}
	((result_object *)wrapper)->owner = (connection *)Py_NewRef(op);
	((result_object *)wrapper)->result = result;
	columns = describe_columns(result);
	if (!columns) {
		Py_DECREF(wrapper);
		return NULL;
	}
	return Py_BuildValue("(NLN)", columns, (long long)count, wrapper);
}

static PyObject *connection_close(PyObject *op, PyObject *ignored)
{
	connection *self = (connection *)op;

	(void)ignored;
	if (!self->closed) {
		self->closed = 1;
		if (self->process == current_process()) {
			int interrupted = self->interrupted;

			BEGIN_REQUEST(self)
			if (interrupted) {
				wire_disconnect(self->server);
			}
			wire_set_timeout(self->server, LOGOUT_TIMEOUT_MS);
			fourd_close(self->server);
			END_REQUEST(self)
		}
		close_wake(self);
		if (PyErr_CheckSignals() != 0) {
			return NULL;
		}
	}
	Py_RETURN_NONE;
}

static PyObject *connection_interrupt(PyObject *op, PyObject *ignored)
{
	connection *self = (connection *)op;

	(void)ignored;
	if (!self->closed && self->wake != INVALID_SOCKET) {
		self->interrupted = 1;
#ifdef _WIN32
		/* shutdown() fails later calls; one that already waits is cancelled. */
		shutdown(self->wake, SD_BOTH);
		CancelIoEx((HANDLE)self->wake, NULL);
#else
		shutdown(self->wake, SHUT_RDWR);
#endif
		close_wake(self);
	}
	Py_RETURN_NONE;
}

static void connection_dealloc(PyObject *op)
{
	connection *self = (connection *)op;
	PyTypeObject *type = Py_TYPE(op);
	freefunc release = (freefunc)PyType_GetSlot(type, Py_tp_free);

	if (self->wake != INVALID_SOCKET) {
		close_wake(self);
	}
	if (self->server) {
		if (self->process == current_process()) {
			wire_disconnect(self->server);
			close_pending(self->server, self->pending);
			fourd_free(self->server);
		} else if (self->server->connected) {
			/* The session belongs to the parent process. Leave without a
			 * word, which a TLS shutdown would be. */
			closesocket(self->server->socket);
		}
	}
	if (self->lock) {
		PyThread_free_lock(self->lock);
	}
	release(op);
	Py_DECREF((PyObject *)type);
}

static PyObject *connection_get_connected(PyObject *op, void *closure)
{
	connection *self = (connection *)op;

	(void)closure;
	return PyBool_FromLong(!self->closed && !self->interrupted && self->server->connected);
}

static PyObject *connection_get_tls(PyObject *op, void *closure)
{
	(void)closure;
	return PyBool_FromLong(fourd_is_tls_active(((connection *)op)->server));
}

static PyMethodDef connection_methods[] = {
	{"execute", connection_execute, METH_VARARGS, NULL},
	{"close", connection_close, METH_NOARGS, NULL},
	{"interrupt", connection_interrupt, METH_NOARGS, NULL},
	{NULL, NULL, 0, NULL},
};

static PyGetSetDef connection_getset[] = {
	{"connected", connection_get_connected, NULL, NULL, NULL},
	{"tls_active", connection_get_tls, NULL, NULL, NULL},
	{NULL, NULL, NULL, NULL, NULL},
};

static PyType_Slot connection_slots[] = {
	{Py_tp_dealloc, connection_dealloc},
	{Py_tp_methods, connection_methods},
	{Py_tp_getset, connection_getset},
	{0, NULL},
};

static PyType_Spec connection_spec = {
	.name = "fourd._native.Connection",
	.basicsize = sizeof(connection),
	.flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_DISALLOW_INSTANTIATION,
	.slots = connection_slots,
};

/* ------------------------------------------------------------------------ */
/* Module                                                                   */
/* ------------------------------------------------------------------------ */

/* connect(connection type, host, port, user, password, connect ms, read ms,
 *         page size, image types, sslmode, ca, cert, key, hostname) */
static PyObject *native_connect(PyObject *module, PyObject *args)
{
	module_state *state = PyModule_GetState(module);
	PyObject *type;
	connection *self;
	FOURD_OPTIONS options;
	const char *host, *user, *password, *image_types;
	unsigned int port, read_timeout;
	int mode, status;
	failure f;

	fourd_options_init(&options);
	if (!PyArg_ParseTuple(args, "OsIssIIIsizzzz:connect", &type, &host, &port, &user, &password,
			&options.connect_timeout_ms, &read_timeout, &options.fetch_page_size, &image_types, &mode,
			&options.tls_ca_file, &options.tls_cert_file, &options.tls_key_file, &options.tls_hostname)) {
		return NULL;
	}
	options.tls_mode = (FOURD_TLS_MODE)mode;
	self = (connection *)PyType_GenericAlloc((PyTypeObject *)type, 0);
	if (!self) {
		return NULL;
	}
	self->wake = INVALID_SOCKET;
	self->process = current_process();
	self->lock = PyThread_allocate_lock();
	self->server = fourd_init();
	if (!self->lock || !self->server) {
		Py_DECREF((PyObject *)self);
		return PyErr_NoMemory();
	}

	memset(&f, 0, sizeof(f));
	BEGIN_REQUEST(self)
	status = wire_connect(self->server, host, port, user, password, image_types, &options);
	if (status == FOURD_OK) {
		wire_set_timeout(self->server, read_timeout);
	} else {
		note_failure(&f, self->server);
	}
	END_REQUEST(self)
	if (status == FOURD_OK) {
		self->wake = duplicate_socket(self->server->socket);
		return (PyObject *)self;
	}
	Py_DECREF((PyObject *)self);
	if (PyErr_CheckSignals() == 0) {
		/* The server answers a bad login with its "ambiguous alias" number. */
		set_error(state, f.code == 1105 ? "28000" : "08001", f.code, f.message);
	}
	return NULL;
}

static PyMethodDef native_methods[] = {
	{"connect", native_connect, METH_VARARGS, NULL},
	{NULL, NULL, 0, NULL},
};

static int add_type(PyObject *module, const char *name, PyType_Spec *spec, PyObject **slot)
{
	PyObject *type = PyType_FromModuleAndSpec(module, spec, NULL);

	if (!type || PyModule_AddObjectRef(module, name, type) != 0) {
		Py_XDECREF(type);
		return 0;
	}
	if (slot) {
		*slot = type;
	} else {
		Py_DECREF(type);
	}
	return 1;
}

static int native_exec(PyObject *module)
{
	module_state *state = PyModule_GetState(module);
	PyObject *datetime = PyImport_ImportModule("datetime");

	if (!datetime) {
		return -1;
	}
	state->date = PyObject_GetAttrString(datetime, "date");
	state->datetime = PyObject_GetAttrString(datetime, "datetime");
	state->timedelta = PyObject_GetAttrString(datetime, "timedelta");
	Py_DECREF(datetime);
	state->error = PyErr_NewException("fourd._native.Error", NULL, NULL);
	if (!state->date || !state->datetime || !state->timedelta || !state->error
			|| PyModule_AddObjectRef(module, "Error", state->error) != 0
			|| !add_type(module, "Result", &result_spec, &state->result_type)
			|| !add_type(module, "Connection", &connection_spec, NULL)
			|| PyModule_AddStringConstant(module, "library_version", fourd_library_version()) != 0) {
		return -1;
	}
	return 0;
}

static int native_traverse(PyObject *module, visitproc visit, void *arg)
{
	module_state *state = PyModule_GetState(module);

	Py_VISIT(state->error);
	Py_VISIT(state->result_type);
	Py_VISIT(state->date);
	Py_VISIT(state->datetime);
	Py_VISIT(state->timedelta);
	return 0;
}

static int native_clear(PyObject *module)
{
	module_state *state = PyModule_GetState(module);

	Py_CLEAR(state->error);
	Py_CLEAR(state->result_type);
	Py_CLEAR(state->date);
	Py_CLEAR(state->datetime);
	Py_CLEAR(state->timedelta);
	return 0;
}

static void native_free(void *module)
{
	native_clear((PyObject *)module);
}

static PyModuleDef_Slot native_slots[] = {
	{Py_mod_exec, native_exec},
	{0, NULL},
};

static struct PyModuleDef native_module = {
	PyModuleDef_HEAD_INIT,
	.m_name = "fourd._native",
	.m_size = sizeof(module_state),
	.m_methods = native_methods,
	.m_slots = native_slots,
	.m_traverse = native_traverse,
	.m_clear = native_clear,
	.m_free = native_free,
};

PyMODINIT_FUNC PyInit__native(void)
{
	return PyModuleDef_Init(&native_module);
}
