/* Stops Gazebo freezing when it draws with the graphics card under WSL.
 *
 * Mesa is the program that passes Gazebo's drawing on to Windows and the card.
 * Its "d3d12" part (seen in Mesa 26.2.4) sometimes takes a lock, and then asks
 * for the same lock again before letting go. It waits for itself for ever: about
 * one start in three froze, with the simulator's clock stopped.
 *
 * This makes the locks Mesa creates "recursive": whoever holds one may take it
 * again. Nobody else's locks change, and no installed file is touched.
 * start_sim.sh builds it and loads it into Gazebo only.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <string.h>

typedef int (*init_fn)(pthread_mutex_t *, const pthread_mutexattr_t *);

int pthread_mutex_init(pthread_mutex_t *lock, const pthread_mutexattr_t *how)
{
    static init_fn real;
    if (!real)
        real = (init_fn)dlsym(RTLD_NEXT, "pthread_mutex_init");

    Dl_info from;       /* which library is asking? */
    if (how || !dladdr(__builtin_return_address(0), &from) || !from.dli_fname
            || !strstr(from.dli_fname, "libgallium"))
        return real(lock, how);

    pthread_mutexattr_t again;
    pthread_mutexattr_init(&again);
    pthread_mutexattr_settype(&again, PTHREAD_MUTEX_RECURSIVE);
    int result = real(lock, &again);
    pthread_mutexattr_destroy(&again);
    return result;
}
