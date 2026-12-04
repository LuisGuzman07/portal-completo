import re
import urllib.request
from urllib.parse import urlparse

from django.db.models import Prefetch, Q
from django.db import transaction
from rest_framework import generics, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.models import registrar_auditoria
from apps.multimedia.models import RecursoMultimedia
from .models import Evento
from .permissions import CanManageEvents
from .serializers import EventoPublicoSerializer, EventoSerializer


class EventoPublicoListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = EventoPublicoSerializer

    def get_queryset(self):
        queryset = Evento.objects.filter(estado='publicado')
        search = self.request.query_params.get('search', '').strip()
        if search:
            queryset = queryset.filter(Q(titulo__icontains=search) | Q(descripcion__icontains=search) | Q(lugar__icontains=search))
        return queryset.select_related('creado_por').prefetch_related(
            Prefetch(
                'recursos_multimedia',
                queryset=RecursoMultimedia.objects.filter(nivel_acceso='publico'),
                to_attr='recursos_publicos',
            )
        )


class EventoAdminListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, CanManageEvents]
    serializer_class = EventoSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        queryset = Evento.objects.select_related('creado_por').prefetch_related('recursos_multimedia')
        estado = self.request.query_params.get('estado', '').strip()
        search = self.request.query_params.get('search', '').strip()
        if estado:
            queryset = queryset.filter(estado=estado)
        if search:
            queryset = queryset.filter(Q(titulo__icontains=search) | Q(descripcion__icontains=search) | Q(lugar__icontains=search))
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        evento = serializer.save(creado_por=self.request.user)
        registrar_auditoria(
            request=self.request, accion='CREAR_EVENTO', entidad='Evento',
            registro_afectado_id=evento.id, detalle=f'Evento creado: {evento.titulo} (estado={evento.estado}).',
        )
        if evento.estado == 'publicado':
            try:
                from apps.common.push_service import enviar_notificacion_push
                fecha_str = evento.fecha_inicio.strftime('%d/%m/%Y %H:%M') if evento.fecha_inicio else ''
                enviar_notificacion_push(
                    titulo=f'📢 Nuevo Evento: {evento.titulo}',
                    cuerpo=f'Lugar: {evento.lugar or "Sede ABOCCRIM"} • Fecha: {fecha_str}',
                    datos={'tipo': 'evento', 'evento_id': str(evento.id)}
                )
            except Exception:
                pass


class EventoAdminDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, CanManageEvents]
    queryset = Evento.objects.select_related('creado_por').prefetch_related('recursos_multimedia')
    serializer_class = EventoSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @transaction.atomic
    def perform_update(self, serializer):
        evento = serializer.save()
        registrar_auditoria(
            request=self.request, accion='ACTUALIZAR_EVENTO', entidad='Evento',
            registro_afectado_id=evento.id,
            detalle=f'Evento actualizado: {evento.titulo} (estado={evento.estado}).',
        )

    @transaction.atomic
    def perform_destroy(self, instance):
        titulo = instance.titulo
        event_id = instance.id
        # Eliminar archivos multimedia asociados
        from apps.multimedia.storage import remove_multimedia_file
        for res in instance.recursos_multimedia.all():
            if not res.ruta_o_url.lower().startswith(('http://', 'https://')):
                remove_multimedia_file(res.ruta_o_url)
            res.delete()
        instance.delete()
        registrar_auditoria(
            request=self.request, accion='ELIMINAR_EVENTO', entidad='Evento',
            registro_afectado_id=event_id,
            detalle=f'Evento eliminado: {titulo}.',
        )


def _extract_coords_from_maps_url(url: str):
    """Extrae (latitud, longitud) desde una URL de Google Maps."""
    # 1. Pin exacto (!3dLAT!4dLNG)
    pin_match = re.search(r'!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)', url)
    if pin_match:
        return float(pin_match.group(1)), float(pin_match.group(2))

    # 2. Parámetros query (?q=LAT,LNG, ?query=LAT,LNG, ?ll=LAT,LNG)
    query_match = re.search(r'[?&](?:q|query|ll|center)=(-?\d+\.\d+)(?:,|%2C)(-?\d+\.\d+)', url)
    if query_match:
        return float(query_match.group(1)), float(query_match.group(2))

    # 3. Centro de vista (@LAT,LNG)
    at_match = re.search(r'@(-?\d+\.\d+),(-?\d+\.\d+)', url)
    if at_match:
        return float(at_match.group(1)), float(at_match.group(2))

    return None


class ResolveMapUrlView(APIView):
    """Resuelve enlaces cortos de Google Maps (maps.app.goo.gl) y extrae latitud/longitud."""
    permission_classes = [IsAuthenticated, CanManageEvents]

    ALLOWED_HOSTS = {
        'maps.app.goo.gl',
        'goo.gl',
        'google.com',
        'www.google.com',
        'maps.google.com',
    }

    def post(self, request):
        raw_url = (request.data.get('url') or '').strip()
        if not raw_url:
            return Response(
                {'detail': 'Ingresa un enlace de Google Maps.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        parsed = urlparse(raw_url)
        host = (parsed.hostname or '').lower()
        if parsed.scheme not in ('http', 'https') or host not in self.ALLOWED_HOSTS:
            return Response(
                {'detail': 'Solo se permiten enlaces válidos de Google Maps (google.com o maps.app.goo.gl).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        coords = _extract_coords_from_maps_url(raw_url)
        resolved_url = raw_url

        if not coords:
            try:
                req = urllib.request.Request(
                    raw_url,
                    headers={'User-Agent': 'Mozilla/5.0 (compatible; ABOCCRIM-Portal/1.0)'},
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    resolved_url = resp.geturl()
                coords = _extract_coords_from_maps_url(resolved_url)
            except Exception as exc:
                return Response(
                    {'detail': f'No se pudo resolver el enlace corto de Google Maps: {exc}'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if not coords:
            return Response(
                {'detail': 'No se encontraron coordenadas en el enlace proporcionado. Copia el enlace completo o pega las coordenadas (latitud, longitud).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({
            'latitud': coords[0],
            'longitud': coords[1],
            'resolved_url': resolved_url,
        })
