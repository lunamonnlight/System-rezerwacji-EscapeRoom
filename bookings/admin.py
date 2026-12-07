from django.contrib import admin

from .models import Booking, BranchSettings, Profile, Review, Room, RoomScheduleTime, Tag, TimeSlot


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "role", "phone"]
    list_filter = ["role"]
    search_fields = ["user__username", "user__email"]


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}


class TimeSlotInline(admin.TabularInline):
    model = TimeSlot
    extra = 0


class RoomScheduleTimeInline(admin.TabularInline):
    model = RoomScheduleTime
    extra = 1


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ["name", "difficulty", "min_players", "max_players", "base_price", "has_actor", "is_active"]
    list_filter = ["is_active", "difficulty", "tags"]
    search_fields = ["name", "description"]
    filter_horizontal = ["tags"]
    inlines = [RoomScheduleTimeInline]  # terminów jest zbyt wiele na listę – zarządza nimi panel /panel/


@admin.register(TimeSlot)
class TimeSlotAdmin(admin.ModelAdmin):
    list_display = ["room", "start", "end", "is_blocked"]
    list_filter = ["room", "is_blocked"]
    date_hierarchy = "start"


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ["id", "customer_name", "user", "slot", "players_count", "status", "source", "total_price", "created_at"]
    list_filter = ["status", "source", "slot__room"]
    search_fields = ["user__username", "user__email", "customer_name", "customer_phone", "slot__room__name"]
    list_select_related = ["user", "slot__room"]


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ["user", "room", "rating", "is_visible", "created_at"]
    list_filter = ["is_visible", "rating", "room"]


@admin.register(BranchSettings)
class BranchSettingsAdmin(admin.ModelAdmin):
    list_display = ["name", "booking_margin_hours", "updated_at"]
