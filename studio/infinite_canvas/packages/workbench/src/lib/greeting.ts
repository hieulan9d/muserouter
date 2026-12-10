export function greeting() {
    const hour = new Date().getHours();
    if (hour < 6) return "Chào buổi đêm";
    if (hour < 12) return "Chào buổi sáng";
    if (hour < 14) return "Chào buổi trưa";
    if (hour < 18) return "Chào buổi chiều";
    return "Chào buổi tối";
}
