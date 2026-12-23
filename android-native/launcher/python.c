/* Python as a program. The official Android build is a library alone, and the app runs the
 * downloader - and the downloader runs gallery-dl - as processes of their own. */
#include <Python.h>

int main(int argc, char **argv) {
    return Py_BytesMain(argc, argv);
}
