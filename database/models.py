"""Domain models, constants, and industry mappings for the central business DB."""

from __future__ import annotations

from typing import Any, Dict, List


LEAD_STAGES: List[str] = [
    "New",
    "Researched",
    "Qualified",
    "Proposal Prepared",
    "Awaiting Approval",
    "Contacted",
    "Interested",
    "Negotiation",
    "Won",
    "Lost",
]

APPROVAL_ACTION_TYPES: List[str] = [
    "external_email",
    "external_message",
    "proposal_send",
    "marketing_publish",
    "payment_action",
    "production_deploy",
    "invoice_issue",
]

TARGET_INDUSTRIES: Dict[str, Dict[str, Any]] = {
    "schools": {
        "label": "Schools & Academies",
        "osm_filters": [('amenity', 'school'), ('amenity', 'kindergarten'), ('amenity', 'college')],
        "recommended_services": [
            "school-management-websites",
            "seo-and-search-engine-optimization",
            "digital-marketing",
        ],
    },
    "hospitals": {
        "label": "Hospitals",
        "osm_filters": [('amenity', 'hospital')],
        "recommended_services": [
            "hospital-and-medical-websites",
            "business-management-systems",
            "seo-and-search-engine-optimization",
        ],
    },
    "clinics": {
        "label": "Clinics & Doctors",
        "osm_filters": [('amenity', 'clinic'), ('amenity', 'doctors'), ('amenity', 'dentist')],
        "recommended_services": [
            "hospital-and-medical-websites",
            "seo-and-search-engine-optimization",
            "ai-automation",
        ],
    },
    "pharmacies": {
        "label": "Pharmacies",
        "osm_filters": [('amenity', 'pharmacy')],
        "recommended_services": [
            "ecommerce-websites",
            "hospital-and-medical-websites",
            "business-management-systems",
        ],
    },
    "real_estate": {
        "label": "Real Estate Agencies",
        "osm_filters": [('office', 'estate_agent')],
        "recommended_services": [
            "real-estate-websites",
            "seo-and-search-engine-optimization",
            "digital-marketing",
        ],
    },
    "hotels": {
        "label": "Hotels & Hospitality",
        "osm_filters": [('tourism', 'hotel'), ('tourism', 'guest_house')],
        "recommended_services": [
            "website-development",
            "seo-and-search-engine-optimization",
            "digital-marketing",
        ],
    },
    "restaurants": {
        "label": "Restaurants & Cafes",
        "osm_filters": [('amenity', 'restaurant'), ('amenity', 'cafe')],
        "recommended_services": [
            "website-development",
            "digital-marketing",
            "seo-and-search-engine-optimization",
        ],
    },
    "car_dealers": {
        "label": "Car Dealers & Automotive",
        "osm_filters": [('shop', 'car'), ('shop', 'car_repair'), ('shop', 'car_parts')],
        "recommended_services": [
            "car-selling-websites",
            "seo-and-search-engine-optimization",
            "digital-marketing",
        ],
    },
    "shops": {
        "label": "Retail & Local Shops",
        "osm_filters": [('shop', 'supermarket'), ('shop', 'clothes'), ('shop', 'electronics'), ('shop', 'furniture')],
        "recommended_services": [
            "ecommerce-websites",
            "website-development",
            "digital-marketing",
        ],
    },
    "manufacturers": {
        "label": "Manufacturers & Industrial",
        "osm_filters": [('man_made', 'works'), ('industrial', 'factory'), ('craft', 'metal_construction')],
        "recommended_services": [
            "business-management-systems",
            "custom-software-development",
            "website-development",
        ],
    },
    "small_businesses": {
        "label": "Small Businesses & Services",
        "osm_filters": [('office', 'company'), ('shop', 'hardware'), ('shop', 'bakery')],
        "recommended_services": [
            "website-development",
            "ai-automation",
            "seo-and-search-engine-optimization",
        ],
    },
}
