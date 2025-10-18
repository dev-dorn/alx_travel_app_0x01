from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import Q, Avg
from django.utils import timezone
from django.core.exceptions import ValidationError
from .models import Listing, Booking, Review
from .serializers import ListingSerializer, BookingSerializer, ReviewSerializer

class ListingViewSet(viewsets.ModelViewSet):
    """
    ViewSet for handling Listing CRUD operations
    """
    serializer_class = ListingSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        queryset = Listing.objects.all().select_related('owner')
        
        # Filter by availability
        available = self.request.query_params.get('available', None)
        if available is not None:
            queryset = queryset.filter(is_available=available.lower() == 'true')
        
        # Filter by location
        city = self.request.query_params.get('city', None)
        if city:
            queryset = queryset.filter(city__icontains=city)
        
        country = self.request.query_params.get('country', None)
        if country:
            queryset = queryset.filter(country__icontains=country)
        
        # Filter by price range
        min_price = self.request.query_params.get('min_price', None)
        max_price = self.request.query_params.get('max_price', None)
        if min_price:
            queryset = queryset.filter(price_per_night__gte=min_price)
        if max_price:
            queryset = queryset.filter(price_per_night__lte=max_price)
        
        # Filter by property type
        property_type = self.request.query_params.get('property_type', None)
        if property_type:
            queryset = queryset.filter(property_type=property_type)
        
        # Filter by number of guests
        guests = self.request.query_params.get('guests', None)
        if guests:
            queryset = queryset.filter(max_guests__gte=guests)
        
        # Filter by owner
        owner = self.request.query_params.get('owner', None)
        if owner:
            queryset = queryset.filter(owner__username=owner)
        
        return queryset

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    @action(detail=True, methods=['get'])
    def bookings(self, request, pk=None):
        """Get all bookings for a specific listing"""
        listing = self.get_object()
        bookings = listing.bookings.all()
        serializer = BookingSerializer(bookings, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def reviews(self, request, pk=None):
        """Get all reviews for a specific listing"""
        listing = self.get_object()
        reviews = listing.reviews.all()
        serializer = ReviewSerializer(reviews, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def average_rating(self, request, pk=None):
        """Get average rating for a listing"""
        listing = self.get_object()
        avg_rating = listing.reviews.aggregate(Avg('rating'))['rating__avg']
        return Response({
            'listing_id': listing.id,
            'listing_title': listing.title,
            'average_rating': avg_rating if avg_rating else 0,
            'total_reviews': listing.reviews.count()
        })

class BookingViewSet(viewsets.ModelViewSet):
    """
    ViewSet for handling Booking CRUD operations
    """
    serializer_class = BookingSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        
        # Users can see their own bookings and bookings for their listings
        if user.is_authenticated:
            return Booking.objects.filter(
                Q(guest=user) | Q(listing__owner=user)
            ).distinct().select_related('listing', 'guest')
        return Booking.objects.none()

    def perform_create(self, serializer):
        listing = serializer.validated_data['listing']
        check_in_date = serializer.validated_data['check_in_date']
        check_out_date = serializer.validated_data['check_out_date']
        num_guests = serializer.validated_data['num_guests']
        
        # Validate number of guests
        if num_guests > listing.max_guests:
            raise ValidationError(f'Number of guests cannot exceed {listing.max_guests}')
        
        # Validate dates
        if check_in_date < timezone.now().date():
            raise ValidationError('Check-in date cannot be in the past')
        
        if check_out_date <= check_in_date:
            raise ValidationError('Check-out date must be after check-in date')
        
        # Check for overlapping bookings
        overlapping_bookings = Booking.objects.filter(
            listing=listing,
            status__in=['pending', 'confirmed'],
            check_in_date__lt=check_out_date,
            check_out_date__gt=check_in_date
        )
        
        if overlapping_bookings.exists():
            raise ValidationError('This listing is already booked for the selected dates')
        
        # Calculate total price
        days = (check_out_date - check_in_date).days
        total_price = days * listing.price_per_night
        
        serializer.save(guest=self.request.user, total_price=total_price)

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        """Confirm a booking (listing owner only)"""
        booking = self.get_object()
        
        if booking.listing.owner != request.user:
            return Response(
                {'error': 'Only the listing owner can confirm bookings'},
                status=status.HTTP_403_FORBIDDEN
            )
        
        if booking.status != 'pending':
            return Response(
                {'error': 'Only pending bookings can be confirmed'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        booking.status = 'confirmed'
        booking.save()
        serializer = self.get_serializer(booking)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel a booking (guest or listing owner)"""
        booking = self.get_object()
        
        if booking.guest != request.user and booking.listing.owner != request.user:
            return Response(
                {'error': 'Only the guest or listing owner can cancel bookings'},
                status=status.HTTP_403_FORBIDDEN
            )
        
        if booking.status in ['cancelled', 'completed']:
            return Response(
                {'error': f'Cannot cancel a booking that is already {booking.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        booking.status = 'cancelled'
        booking.save()
        serializer = self.get_serializer(booking)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def my_bookings(self, request):
        """Get current user's bookings"""
        bookings = Booking.objects.filter(guest=request.user)
        serializer = self.get_serializer(bookings, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def hosting_bookings(self, request):
        """Get bookings for listings owned by current user"""
        bookings = Booking.objects.filter(listing__owner=request.user)
        serializer = self.get_serializer(bookings, many=True)
        return Response(serializer.data)

class ReviewViewSet(viewsets.ModelViewSet):
    """
    ViewSet for handling Review CRUD operations
    """
    serializer_class = ReviewSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        
        # Users can see their own reviews and reviews for their listings
        if user.is_authenticated:
            return Review.objects.filter(
                Q(guest=user) | Q(listing__owner=user)
            ).distinct().select_related('listing', 'guest')
        return Review.objects.none()

    def perform_create(self, serializer):
        listing = serializer.validated_data['listing']
        guest = self.request.user
        
        # Check if user has completed a booking for this listing
        completed_booking = Booking.objects.filter(
            listing=listing,
            guest=guest,
            status='completed',
            check_out_date__lt=timezone.now().date()
        ).exists()
        
        if not completed_booking:
            raise ValidationError('You can only review listings you have stayed at')
        
        # Check if user has already reviewed this listing
        existing_review = Review.objects.filter(listing=listing, guest=guest).exists()
        if existing_review:
            raise ValidationError('You have already reviewed this listing')
        
        serializer.save(guest=guest)

    @action(detail=False, methods=['get'])
    def my_reviews(self, request):
        """Get current user's reviews"""
        reviews = Review.objects.filter(guest=request.user)
        serializer = self.get_serializer(reviews, many=True)
        return Response(serializer.data)