"""
Debug and utility tools for development and monitoring.
Fonctions pures de debug, logging et mesure de performance.
"""

import time
from typing import Any, Dict, List, Optional


def format_elapsed_time(seconds: float) -> str:
    """
    Format elapsed time in seconds to a human-readable string.
    
    Args:
        seconds (float): Time in seconds
        
    Returns:
        str: Formatted time string (e.g., "2m 35s", "1h 1m 1s", "45s")
        
    Examples:
        >>> format_elapsed_time(45.2)
        "45s"
        >>> format_elapsed_time(125.7)
        "2m 5s"
        >>> format_elapsed_time(3665.3)
        "1h 1m 5s"
    """
    if seconds < 60:
        return f"{int(seconds)}s"
    
    minutes = int(seconds // 60)
    remaining_seconds = int(seconds % 60)
    
    if minutes < 60:
        if remaining_seconds == 0:
            return f"{minutes}m"
        return f"{minutes}m {remaining_seconds}s"
    
    hours = minutes // 60
    remaining_minutes = minutes % 60
    
    if remaining_minutes == 0 and remaining_seconds == 0:
        return f"{hours}h"
    elif remaining_seconds == 0:
        return f"{hours}h {remaining_minutes}m"
    elif remaining_minutes == 0:
        return f"{hours}h {remaining_seconds}s"
    else:
        return f"{hours}h {remaining_minutes}m {remaining_seconds}s"


class Timer:
    """
    Simple timer utility for measuring execution time.
    
    Usage:
        # As context manager
        with Timer("operation_name") as timer:
            # do something
            pass
        print(f"Operation took: {timer.elapsed_formatted}")
        
        # Manual usage
        timer = Timer("manual_operation")
        timer.start()
        # do something
        timer.stop()
        print(f"Duration: {timer.elapsed_formatted}")
    """
    
    def __init__(self, name: str = "Timer"):
        """
        Initialize timer.
        
        Args:
            name (str): Name for this timer instance
        """
        self.name = name
        self.start_time: Optional[float] = None
        self.end_time: Optional[float] = None
    
    def start(self) -> 'Timer':
        """Start the timer."""
        self.start_time = time.time()
        self.end_time = None
        return self
    
    def stop(self) -> 'Timer':
        """Stop the timer."""
        if self.start_time is None:
            raise ValueError("Timer not started. Call start() first.")
        self.end_time = time.time()
        return self
    
    @property
    def elapsed(self) -> float:
        """Get elapsed time in seconds."""
        if self.start_time is None:
            return 0.0
        end = self.end_time if self.end_time is not None else time.time()
        return end - self.start_time
    
    @property
    def elapsed_formatted(self) -> str:
        """Get formatted elapsed time."""
        return format_elapsed_time(self.elapsed)
    
    def __enter__(self) -> 'Timer':
        """Context manager entry."""
        return self.start()
    
    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Context manager exit."""
        self.stop()
        
    def __str__(self) -> str:
        """String representation."""
        return f"{self.name}: {self.elapsed_formatted}"


def log_function_timing(func_name: str, start_time: float, end_time: Optional[float] = None) -> str:
    """
    Log function timing information.
    
    Args:
        func_name (str): Name of the function
        start_time (float): Start timestamp
        end_time (Optional[float]): End timestamp (current time if None)
        
    Returns:
        str: Formatted timing message
    """
    if end_time is None:
        end_time = time.time()
    
    elapsed = end_time - start_time
    formatted_time = format_elapsed_time(elapsed)
    
    return f"Function '{func_name}' completed in {formatted_time}"


def benchmark_function(func, *args, iterations: int = 1, **kwargs) -> Dict[str, Any]:
    """
    Benchmark a function execution.
    
    Args:
        func: Function to benchmark
        *args: Positional arguments for the function
        iterations (int): Number of iterations to run
        **kwargs: Keyword arguments for the function
        
    Returns:
        Dict[str, Any]: Benchmark results including times and statistics
    """
    if iterations < 1:
        raise ValueError("Iterations must be at least 1")
    
    times = []
    results = []
    
    for i in range(iterations):
        start_time = time.time()
        try:
            result = func(*args, **kwargs)
            results.append(result)
        except Exception as e:
            results.append(e)
        end_time = time.time()
        times.append(end_time - start_time)
    
    total_time = sum(times)
    avg_time = total_time / iterations
    min_time = min(times)
    max_time = max(times)
    
    return {
        'function_name': getattr(func, '__name__', str(func)),
        'iterations': iterations,
        'total_time': total_time,
        'average_time': avg_time,
        'min_time': min_time,
        'max_time': max_time,
        'times': times,
        'results': results,
        'total_time_formatted': format_elapsed_time(total_time),
        'average_time_formatted': format_elapsed_time(avg_time),
        'min_time_formatted': format_elapsed_time(min_time),
        'max_time_formatted': format_elapsed_time(max_time)
    }


def log_memory_usage():
    """
    Log current memory usage (if psutil is available).
    
    Returns:
        Dict[str, Any]: Memory usage information
    """
    try:
        import psutil
        process = psutil.Process()
        memory_info = process.memory_info()
        
        return {
            'rss': memory_info.rss,  # Resident Set Size
            'vms': memory_info.vms,  # Virtual Memory Size
            'rss_mb': memory_info.rss / 1024 / 1024,
            'vms_mb': memory_info.vms / 1024 / 1024,
            'percent': process.memory_percent()
        }
    except ImportError:
        return {'error': 'psutil not available'}
    except Exception as e:
        return {'error': str(e)}


def debug_log(message: str, level: str = "INFO", timestamp: bool = True) -> None:
    """
    Simple debug logging utility.
    
    Args:
        message (str): Message to log
        level (str): Log level (DEBUG, INFO, WARNING, ERROR)
        timestamp (bool): Include timestamp in output
    """
    if timestamp:
        current_time = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{current_time}] [{level}] {message}")
    else:
        print(f"[{level}] {message}")


def validate_article_structure(article_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Valide la structure basique d'un article sans modification.
    
    Args:
        article_data: Données de l'article
        
    Returns:
        Dict avec le résultat de la validation
    """
    required_fields = ['title', 'url', 'content', 'source_name']
    optional_fields = ['description', 'publish_date', 'hash', 'persons', 'companies', 'topics']
    
    result = {
        'valid': True,
        'missing_required': [],
        'present_optional': [],
        'field_sizes': {},
        'total_size': 0
    }
    
    # Vérifier les champs requis
    for field in required_fields:
        if field not in article_data or not article_data[field]:
            result['missing_required'].append(field)
            result['valid'] = False
    
    # Vérifier les champs optionnels présents
    for field in optional_fields:
        if field in article_data and article_data[field]:
            result['present_optional'].append(field)
    
    # Calculer les tailles
    total_size = 0
    for key, value in article_data.items():
        if isinstance(value, str):
            size = len(value.encode('utf-8'))
            result['field_sizes'][key] = size
            total_size += size
        elif isinstance(value, (list, dict)):
            import json
            size = len(json.dumps(value).encode('utf-8'))
            result['field_sizes'][key] = size
            total_size += size
    
    result['total_size'] = total_size
    
    return result