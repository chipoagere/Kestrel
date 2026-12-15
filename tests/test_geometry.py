import pytest

from kestrel_core import geometry as g

SQUARE = [(0, 0), (10, 0), (10, 10), (0, 10)]


def test_point_in_polygon():
    assert g.point_in_polygon((5, 5), SQUARE)
    assert not g.point_in_polygon((15, 5), SQUARE)
    assert not g.point_in_polygon((-1, -1), SQUARE)


def test_distance_to_boundary_inside_and_outside():
    assert g.distance_to_boundary((5, 5), SQUARE) == pytest.approx(5)
    assert g.distance_to_boundary((13, 5), SQUARE) == pytest.approx(3)
    # Off a corner, the nearest point is the corner itself: 3-4-5 triangle.
    assert g.distance_to_boundary((13, 14), SQUARE) == pytest.approx(5)


def test_inside_with_margin():
    assert g.inside_with_margin((12, 5), SQUARE, margin=3)
    assert not g.inside_with_margin((14, 5), SQUARE, margin=3)


def test_area():
    assert g.polygon_area(SQUARE) == pytest.approx(100)
    assert g.polygon_area([(0, 0), (1, 1), (2, 2)]) == pytest.approx(0)


def test_simple_polygon_detects_figure_of_eight():
    assert g.is_simple_polygon(SQUARE)
    bowtie = [(0, 0), (10, 10), (10, 0), (0, 10)]
    assert not g.is_simple_polygon(bowtie)


def test_segments_touching_at_endpoint_count_as_intersecting():
    assert g.segments_intersect((0, 0), (5, 5), (5, 5), (10, 0))
    assert not g.segments_intersect((0, 0), (1, 0), (0, 1), (1, 1))
